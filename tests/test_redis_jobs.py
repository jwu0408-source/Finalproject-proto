"""Redis 보조 저장소와 Celery 처리 작업(10_architecture §10). Redis가 없으면 Redis 시험은 건너뛰고 메모리 대체 동작만 확인한다. S0_TEST_URL 필요(처리 작업 시험)."""
import json
import time

import pytest

from interview_app import mailer as MAIL
from interview_app import redis_store as RS
from interview_app.config import load_settings
from conftest import needs_db

S = load_settings()


def redis_up() -> bool:
    return RS.client(S) is not None


class Cfg:
    """settings 일부를 덮어쓴 읽기 전용 설정."""
    def __init__(self, **over):
        self.over = over

    def get(self, k):
        return self.over[k] if k in self.over else S.get(k)


needs_redis = pytest.mark.skipif(not redis_up(), reason="Redis 서버가 없음")


@needs_redis
def test_fail_counter_uses_redis_with_ttl_prefix_and_window():
    fc = RS.FailCounter("test", S)
    fc.clear()
    who = f"User{time.time_ns()}@x.com"
    for _ in range(3):
        fc.add(who, 60)
    assert fc.count(who, 60) == 3 and fc.count(who.upper(), 60) == 3                              # 이메일 대소문자 구분 없이 하나
    r = RS.client(S)
    keys = list(r.scan_iter(f"{S.get('redis.key_prefix')}fail:test:*"))
    assert len(keys) == 1 and keys[0].startswith(S.get("redis.key_prefix")) and 0 < r.ttl(keys[0]) <= 61   # 모든 키에 TTL
    assert fc.count(who, 0.001) == 0                                                                 # 창 밖 기록은 세지 않는다
    fc.reset(who)
    assert fc.count(who, 60) == 0 and not list(r.scan_iter(f"{S.get('redis.key_prefix')}fail:test:*"))
    fc.clear()


@needs_redis
def test_no_redis_key_without_ttl_is_left_behind_by_the_app():
    """앱이 만든 키는 모두 TTL이 있다(체크포인트·State·개인정보는 올리지 않는다는 규칙의 최소 확인: TTL 없는 키가 없다)."""
    r = RS.client(S)
    for k in r.scan_iter(f"{S.get('redis.key_prefix')}*"):
        assert r.ttl(k) != -1, k


def test_fail_counter_falls_back_to_memory_when_redis_is_off_or_unreachable():
    off = Cfg(**{"redis.enabled": False})
    fc = RS.FailCounter("mem", off)
    for _ in range(2):
        fc.add("a@b.com", 60)
    assert fc.count("A@b.com", 60) == 2 and fc.count("c@d.com", 60) == 0
    fc.reset("a@b.com")
    assert fc.count("a@b.com", 60) == 0
    bad = Cfg(**{"redis.enabled": True, "redis.url": "redis://127.0.0.1:1/0", "redis.socket_timeout_s": 0.2})
    RS._down_until = 0
    fc2 = RS.FailCounter("mem2", bad)
    fc2.add("x@y.com", 60)                                                                             # 접속이 안 돼도 멈추지 않는다
    assert fc2.count("x@y.com", 60) == 1
    RS._down_until = 0


def test_mail_backend_auto_picks_smtp_only_when_every_value_is_filled(monkeypatch):
    keys = ("MAIL_HOST", "MAIL_PORT", "MAIL_USER", "MAIL_PASSWORD", "MAIL_FROM")
    for k in keys:
        monkeypatch.delenv(k, raising=False)
    assert MAIL.Mailer(S, backend=None).backend == ("file" if S.get("mail.backend") == "auto" else S.get("mail.backend"))
    cfg = Cfg(**{"mail.backend": "auto"})
    assert MAIL.Mailer(cfg).backend == "file"
    for k in keys[:-1]:
        monkeypatch.setenv(k, "x")
    assert MAIL.Mailer(cfg).backend == "file"                                                         # 하나라도 비면(MAIL_FROM) 실제 발송하지 않는다
    monkeypatch.setenv("MAIL_FROM", "채용팀 <a@b.com>")
    assert MAIL.Mailer(cfg).backend == "smtp"
    monkeypatch.setenv("MAIL_PASSWORD", "")
    assert MAIL.Mailer(cfg).backend == "file"                                                         # 비밀번호가 비어 있으면 파일 발신함


def test_celery_beat_schedule_comes_from_settings_and_redis_is_the_broker():
    from interview_app import tasks
    sched = tasks.app.conf.beat_schedule["daily-jobs"]
    assert sched["task"] == "interview.daily_jobs" and tasks.daily_jobs.name == "interview.daily_jobs"
    assert str(sched["schedule"].hour) == str({S.get("jobs.daily_hour")}) and str(sched["schedule"].minute) == str({S.get("jobs.daily_minute")})
    assert tasks.app.conf.timezone == S.get("jobs.timezone") and tasks.URL.startswith("redis://")
    assert tasks.app.conf.task_serializer == "json" and tasks.app.conf.task_time_limit == S.get("jobs.task_time_limit_s")


@needs_db
def test_daily_jobs_run_no_show_and_hold_expiry_and_report_only_counts(s0_db_url, conn, new_app):
    """처리 작업 본문: 불참·보류 만료를 돌리고 결과에는 개수·오류 코드만 담는다(이름·연락처·점수 없음). 다시 돌려도 중복 처리가 없다."""
    from interview_app.llm.providers import FakeProvider
    from interview_app.llm.router import LLMRouter
    from interview_app.runtime import Runtime
    from interview_app.tasks import run_daily_jobs
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="anthropic", model="x", is_onprem=False), onprem=FakeProvider(f, name="ollama", model="x", is_onprem=True))
    new_app("T01_kim")
    with Runtime(S, s0_db_url, router) as rt:
        out = run_daily_jobs(rt)
        assert set(out) == {"no_show", "hold_expiry"} and all(set(v) == {"done", "flags"} and isinstance(v["done"], int) for v in out.values())
        blob = json.dumps(out, ensure_ascii=False)
        assert "김도윤" not in blob and "@" not in blob and "점수" not in blob
        again = run_daily_jobs(rt)
        assert again["no_show"]["done"] == 0 and again["hold_expiry"]["done"] == 0                  # 한 번 처리한 건은 다시 처리하지 않는다


@needs_redis
def test_draft_store_keeps_code_in_redis_with_ttl_and_overwrites():
    ds = RS.DraftStore(S)
    app = 9_000_000 + int(time.time()) % 1000
    ds.put(app, 1, {"code": "print(1)", "lang": "python", "note": "메모"})
    ds.put(app, 1, {"code": "print(2)", "lang": "python", "note": ""})               # 같은 칸은 덮어쓴다
    assert ds.get(app, 1) == {"code": "print(2)", "lang": "python", "note": ""} and ds.get(app, 2) is None
    k = ds._key(app, 1)
    r = RS.client(S)
    assert 0 < r.ttl(k) <= S.get("exam.draft_ttl_s")                                   # 모든 키에 TTL
    r.delete(k)


def test_draft_store_falls_back_to_memory_and_expires():
    off = Cfg(**{"redis.enabled": False, "exam.draft_ttl_s": 1})
    ds = RS.DraftStore(off)
    ds.put(7, 3, {"code": "x", "lang": "java", "note": ""})
    assert ds.get(7, 3)["code"] == "x"                                                  # Redis 없이도 같은 동작
    time.sleep(1.2)
    assert ds.get(7, 3) is None                                                         # 시간이 지나면 사라진다


def test_timer_store_keeps_start_once_and_sums_pauses_without_redis():
    """코딩 타이머 기준: 시작은 처음 한 번만(다시 들어와도 되돌아가지 않음), 3번 준비 중 정지 시간은 한 번만 합산, Redis 없이도 같은 동작."""
    ts = RS.TimerStore(Cfg(**{"redis.enabled": False}))
    assert ts.state(1)["start_ms"] is None
    a = ts.start(1)
    time.sleep(0.05)
    b = ts.start(1)                                                                   # 창을 닫았다 다시 들어와 시작을 눌러도
    assert b["start_ms"] == a["start_ms"] and b["paused_ms"] == 0                      # 시작 시각이 그대로다
    ts.pause(1)
    p1 = ts.state(1)["pause_ms"]
    time.sleep(0.05)
    ts.pause(1)                                                                       # 멈춘 상태에서 또 불러도 멈춘 시각은 그대로
    assert ts.state(1)["pause_ms"] == p1
    ts.resume(1)
    st = ts.state(1)
    assert st["pause_ms"] is None and st["paused_ms"] >= 40
    paused = st["paused_ms"]
    ts.resume(1)                                                                      # 이미 다시 흐르는데 또 불러도 더하지 않는다
    assert ts.state(1)["paused_ms"] == paused
    ts.pause(99)                                                                      # 시작 전에 멈추려 해도 아무것도 만들지 않는다
    assert ts.state(99)["start_ms"] is None and ts.state(99)["pause_ms"] is None


@needs_redis
def test_timer_store_in_redis_has_ttl_and_survives_a_new_store_object():
    app = 9_100_000 + int(time.time()) % 1000
    s1 = RS.TimerStore(S)
    a = s1.start(app)
    b = RS.TimerStore(S).start(app)                                                    # 다른 객체(서버 프로세스)로 다시 들어와도 같은 시작
    assert a["start_ms"] == b["start_ms"]
    r = RS.client(S)
    assert 0 < r.ttl(s1._key(app)) <= S.get("exam.timer_ttl_s")                        # 모든 키에 TTL
    r.delete(s1._key(app))
