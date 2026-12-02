"""5단계 처리 작업: 불참(no_show) · 보류 만료 재개 신호 · 안내 목록 · 보관 목록·체크포인트 삭제. 실제 DB + 가짜 LLM. S0_TEST_URL 필요."""
import pytest

from interview_app.batch import jobs as B
from interview_app.config import load_settings
from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.s0.decide import save_decision
from interview_app.s0.invite import issue_invite
from interview_app.s0.schemas import HrDecision
from interview_app.s0.graph import resume as s0_resume, run_config as s0_cfg
from interview_app.s3.posting import resume as p_resume
from conftest import needs_db
from test_s0_graph import build as build_s0, human, start_waiting, status
from test_s2_graph import interview_app  # noqa: F401
from test_s3_graph import finished  # noqa: F401
from test_s3_posting import close, decide, graph as posting_graph, make_reports, pair_reply, posting, rank_router  # noqa: F401
from interview_app.s3.posting import start as p_start, waiting as p_waiting

pytestmark = needs_db
S = load_settings()


def passed(conn, new_app):
    app = new_app("T01_kim")
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    return app


def test_expired_invite_and_closed_posting_become_no_show_and_get_a_retention_date(conn, new_app, posting):
    a1, a2 = new_app("T01_kim", posting=posting), new_app("T01_kim", posting=posting)
    for a in (a1, a2):
        assert save_decision(conn, a, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
        conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (a,))
    issue_invite(conn, a1, "담당관A")                                 # 링크 보냈지만 안 열었음
    assert status_of(conn, a1) == "invite_sent" and B.no_show_ids(conn).count(a1) == 0       # 열려 있는 공고: 아직 불참 아님
    close(conn, posting)                                              # 공고 마감 → 링크 만료 상한
    assert a1 in B.no_show_ids(conn) and a2 not in B.no_show_ids(conn)                       # coding_waiting은 대상 아님
    rep = B.run_no_show(conn)
    assert a1 in rep.done and not [f for f in rep.flags if f.startswith(f"{a1}:")]
    assert status_of(conn, a1) == "no_show" and status_of(conn, a2) == "coding_waiting"
    assert conn.execute("SELECT retain_until IS NOT NULL FROM applications WHERE application_id=%s", (a1,)).fetchone()[0]
    assert B.run_no_show(conn).done.count(a1) == 0                    # 다시 돌려도 중복 처리 없음


def test_application_in_progress_at_close_becomes_no_show(conn, finished, posting):
    app = finished(totals=(80,), posting=posting)                     # 화상까지 마쳤지만 상태는 interview
    close(conn, posting)
    assert app in B.no_show_ids(conn)
    assert app in B.run_no_show(conn).done and status_of(conn, app) == "no_show"


def test_db_refusal_is_recorded_as_a_flag_and_changes_nothing(conn, new_app, posting):
    app = passed(conn, new_app)
    assert B.mark_no_show(conn, app) is not None                      # 코딩 대기 → 불참은 허용 전이가 아님
    assert status_of(conn, app) == "coding_waiting"


def status_of(conn, app):
    return conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0]


def test_screening_hold_expiry_sends_a_resume_signal_and_the_node_rejects_as_system(s0_db_url, conn, new_app):
    app, _ = start_waiting(s0_db_url, new_app)
    with open_checkpointer(s0_db_url) as saver:
        g = build_s0(s0_db_url, saver)
        s0_resume(g, S, app, human("hold"))
        conn.execute("UPDATE hiring_policy SET hold_days=0")
        try:
            assert (app, "screening") in [(a, s) for a, s, _ in B.expired_holds(conn)]
            real = B.make_resumers(S, g, None)[0]
            rep = B.run_hold_expiry(conn, resume_screening=lambda a: real(a) if a == app else {}, resume_final=lambda p, a: {})
        finally:
            conn.execute("UPDATE hiring_policy SET hold_days=3")
        assert g.get_state(s0_cfg(S, app)).next == ()
    assert app in rep.done and status_of(conn, app) == "screen_rejected"
    assert conn.execute("SELECT decided_by FROM screening_decisions WHERE application_id=%s ORDER BY decision_id DESC LIMIT 1", (app,)).fetchone()[0] == "system:hold_expired"


def test_final_hold_expiry_goes_through_the_posting_graph(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 95))
    close(conn, posting)
    router, _ = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = posting_graph(s0_db_url, saver, router)
        p_start(g, S, posting)
        second = conn.execute("SELECT application_id FROM v_llm_ranking_latest WHERE posting_code=%s ORDER BY position DESC LIMIT 1", (posting,)).fetchone()[0]
        rid = conn.execute("SELECT report_id FROM final_report WHERE application_id=%s", (second,)).fetchone()[0]
        p_resume(g, S, posting, decide(rid, "hold"))
        conn.execute("UPDATE hiring_policy SET hold_days=0")
        try:
            real = B.make_resumers(S, None, g)[1]
            rep = B.run_hold_expiry(conn, resume_screening=lambda a: {}, resume_final=lambda p, a: real(p, a) if a == second else {})
        finally:
            conn.execute("UPDATE hiring_policy SET hold_days=3")
        assert p_waiting(g, S, posting)                               # 다른 지원자가 남아 있어 계속 대기
    assert second in rep.done and status_of(conn, second) == "final_fail"
    assert conn.execute("SELECT decided_by FROM final_decisions WHERE application_id=%s ORDER BY decision_id DESC LIMIT 1", (second,)).fetchone()[0] == "system:hold_expired"


def test_a_refused_expiry_is_reported_not_raised(s0_db_url, conn, new_app):
    app, _ = start_waiting(s0_db_url, new_app)
    with open_checkpointer(s0_db_url) as saver:
        g = build_s0(s0_db_url, saver)
        s0_resume(g, S, app, human("hold"))                           # 보류했지만 기간(3일)이 안 지남
        out = s0_resume(g, S, app, {"phase": "HR1", "hold_expired": True})
        assert any("HOLD_NOT_EXPIRED" in f for f in out["flags"]) and status_of(conn, app) == "submitted"


def test_notice_list_drops_an_application_once_the_notice_is_recorded(conn, new_app):
    app = new_app("T01_kim")
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="reject", decided_by="담당관A", reason="요건 미충족")).flag is None
    rows = {r["application_id"]: r for r in B.notice_due(conn)}
    assert rows[app]["kind"] == "reject" and rows[app]["stage"] == "screening"
    B.record_notice(conn, app, "reject", "screening", "담당관A")
    assert app not in {r["application_id"] for r in B.notice_due(conn)}
    assert conn.execute("SELECT count(*) FROM applicant_notice WHERE application_id=%s", (app,)).fetchone()[0] == 1


def test_retention_list_and_checkpoint_deletion(s0_db_url, conn, new_app):
    app, _ = start_waiting(s0_db_url, new_app)                        # 체크포인트가 생김
    with open_checkpointer(s0_db_url) as saver:
        g = build_s0(s0_db_url, saver)
        assert g.get_state(s0_cfg(S, app)).values                     # 있음
        s0_resume(g, S, app, human("reject"))
        assert app not in {r["application_id"] for r in B.retention_due(conn)}                 # 보관 기한 전
        conn.execute("UPDATE applications SET retain_until = now() - interval '1 day' WHERE application_id=%s", (app,))
        assert app in {r["application_id"] for r in B.retention_due(conn)}
        assert B.delete_checkpoints(saver, app) == [str(app), f"S1-{app}", f"S2-{app}", f"S3-{app}"]
        assert not g.get_state(s0_cfg(S, app)).values                 # 체크포인트 행이 지워짐
    assert status_of(conn, app) == "screen_rejected"                  # 원본 행은 그대로 (삭제는 OPEN-E6)


def test_run_daily_continues_after_a_job_error(conn, monkeypatch):
    def boom(c):
        import psycopg
        raise psycopg.errors.UndefinedTable("x")
    monkeypatch.setattr(B, "run_no_show", boom)
    out = B.run_daily(conn, resume_screening=lambda a: {}, resume_final=lambda p, a: {})
    assert out["no_show"].flags[0].startswith("job:") and "hold_expiry" in out


def _to_invite_sent(conn, new_app, posting):
    a = new_app("T01_kim", posting=posting)
    assert save_decision(conn, a, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (a,))
    return a, issue_invite(conn, a, "담당관A")


def _start_coding(conn, a, token):
    from interview_app.s0.invite import start_with_token
    start_with_token(conn, token, f"S1-{a}", "t")                     # 링크 사용 · 코딩 세션 · 상태 coding


def _start_interview(conn, a, token):
    _start_coding(conn, a, token)
    conn.execute("UPDATE coding_session SET ended_at = now() WHERE application_id=%s", (a,))
    conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (a,))
    conn.execute("""INSERT INTO interview_session (application_id, graph_version, corpus_version, start_band, band_source, consent_api)
                    SELECT %s, 't', corpus_version, '중', 'default', true FROM corpus_versions WHERE is_active""", (a,))


def _beat(conn, app, minutes_ago, phase):
    conn.execute("""INSERT INTO exam_heartbeat (application_id, phase, last_seen_at) VALUES (%s, %s, now() - make_interval(mins => %s))
                    ON CONFLICT (application_id) DO UPDATE SET phase = EXCLUDED.phase, last_seen_at = EXCLUDED.last_seen_at""", (app, phase, minutes_ago))


def _close_ago(conn, code, minutes):
    conn.execute("UPDATE job_postings SET closed_at = now() - make_interval(mins => %s), closed_by='담당관A' WHERE posting_code=%s", (minutes, code))


def _copy_posting(conn):
    import time
    code = f"JP-XB{time.time_ns() % 10**9}"
    conn.execute("CREATE TEMP TABLE _p2 AS SELECT * FROM job_postings WHERE posting_code='JP-BE-01'")
    conn.execute("UPDATE _p2 SET posting_code=%s, closed_at=NULL, closed_by=NULL, close_reason=NULL, close_at=NULL", (code,))
    conn.execute("INSERT INTO job_postings SELECT * FROM _p2")
    conn.execute("DROP TABLE _p2")
    return code


def test_sessions_with_a_live_signal_are_left_alone_at_close_and_cut_off_when_the_signal_stops(conn, new_app, posting):
    """계정주 11-13 / 0036: 기간 끝 시점에 접속 신호(heartbeat)가 inactive_minutes 안인 응시 중 세션(coding·interview)은 이번에 불참으로 바꾸지 않는다.
    코딩은 입력이 아니라 신호 기준이라 **제출 없이 신호만 있어도** 제외한다. 신호가 없거나 inactive_minutes 넘게 끊기면 대상이다(D3)."""
    inactive = S.get("exam.inactive_minutes")
    ids = {}
    for name in ("sent", "code_live", "code_quiet", "code_nosignal", "talk_live", "talk_quiet"):
        a, tok = _to_invite_sent(conn, new_app, posting)
        ids[name] = a
        if name.startswith("code"):
            _start_coding(conn, a, tok)                                                      # 코딩 세션은 있지만 제출은 한 번도 없다
        elif name.startswith("talk"):
            _start_interview(conn, a, tok)
    _beat(conn, ids["code_live"], inactive - 4, "coding")                                    # 신호가 최근(허용 안): 제출 없이 신호만 있음
    _beat(conn, ids["code_quiet"], inactive + 1, "coding")                                   # 신호가 inactive_minutes 보다 오래됨(허용 밖)
    _beat(conn, ids["talk_live"], inactive - 4, "interview")
    _beat(conn, ids["talk_quiet"], inactive + 1, "interview")
    _close_ago(conn, posting, 1)                                                             # 기간 끝 1분 뒤 = 추가 시간 안
    assert conn.execute("SELECT count(*) FROM coding_submission").fetchone()[0] >= 0         # (제출 유무는 판정에 쓰이지 않는다)
    due = B.no_show_ids(conn)
    assert {ids["sent"], ids["code_quiet"], ids["code_nosignal"], ids["talk_quiet"]} <= set(due)       # 안 열었음 · 끊김 · 신호 없음 → 대상(D3)
    assert ids["code_live"] not in due and ids["talk_live"] not in due                       # 신호가 살아 있으면 이번엔 제외(코딩은 제출 없이도)
    rep = B.run_no_show(conn)
    assert {ids["sent"], ids["code_quiet"], ids["code_nosignal"], ids["talk_quiet"]} <= set(rep.done)
    assert status_of(conn, ids["code_live"]) == "coding" and status_of(conn, ids["talk_live"]) == "interview"
    # 신호가 멈추면(inactive_minutes 넘게) 다음 처리에서 대상이 된다
    _beat(conn, ids["code_live"], inactive + 1, "coding")
    _beat(conn, ids["talk_live"], inactive + 1, "interview")
    assert ids["code_live"] in B.no_show_ids(conn) and ids["talk_live"] in B.no_show_ids(conn)


def test_a_live_signal_does_not_keep_a_session_past_the_after_deadline_grace(conn, new_app, posting):
    """기간 끝 + exam.after_deadline_grace_minutes 안이면 신호가 살아 있는 세션은 제외, 넘으면 접속 중이어도 끊김으로 보고 대상(D3)."""
    grace = S.get("exam.after_deadline_grace_minutes")
    other = _copy_posting(conn)
    inside, tok1 = _to_invite_sent(conn, new_app, posting)
    outside, tok2 = _to_invite_sent(conn, new_app, other)
    _start_coding(conn, inside, tok1)
    _start_coding(conn, outside, tok2)
    _beat(conn, inside, 0, "coding")
    _beat(conn, outside, 0, "coding")                                                        # 둘 다 방금 신호를 보냈다
    _close_ago(conn, posting, grace - 1)                                                     # 추가 시간 안
    _close_ago(conn, other, grace + 1)                                                       # 추가 시간 소진
    due = B.no_show_ids(conn)
    assert inside not in due                                                                 # 신호가 살아 있고 추가 시간 안: 제외
    assert outside in due                                                                    # 추가 시간을 넘김: 접속 중이어도 대상
    assert outside in B.run_no_show(conn).done and status_of(conn, outside) == "no_show" and status_of(conn, inside) == "coding"


def test_the_two_values_are_read_from_settings(conn, new_app, posting, monkeypatch):
    """exam.inactive_minutes·exam.after_deadline_grace_minutes 는 설정에서 읽는다 — 값을 바꾸면 판정이 바뀐다."""
    import interview_app.config as cfg

    class Tuned:
        def __init__(self, inactive, grace):
            self.v = {"exam.inactive_minutes": inactive, "exam.after_deadline_grace_minutes": grace}

        def get(self, k):
            return self.v.get(k, S.get(k))

    a, tok = _to_invite_sent(conn, new_app, posting)
    _start_coding(conn, a, tok)
    _beat(conn, a, 3, "coding")                                                              # 신호가 3분 전
    _close_ago(conn, posting, 10)                                                            # 기간 끝 10분 뒤
    monkeypatch.setattr(cfg, "load_settings", lambda *args, **kw: Tuned(5, 30))
    assert a not in B.no_show_ids(conn)                                                      # 5분 안, 추가 시간 30분 안 → 제외
    monkeypatch.setattr(cfg, "load_settings", lambda *args, **kw: Tuned(2, 30))
    assert a in B.no_show_ids(conn)                                                          # 끊김 기준을 2분으로 → 3분 전 신호는 끊김
    monkeypatch.setattr(cfg, "load_settings", lambda *args, **kw: Tuned(5, 5))
    assert a in B.no_show_ids(conn)                                                          # 추가 시간을 5분으로 → 10분 지났으므로 대상
    assert S.get("exam.inactive_minutes") == 5 and S.get("exam.after_deadline_grace_minutes") == 30 and S.get("exam.heartbeat_seconds") == 30
