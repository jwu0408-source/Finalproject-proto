"""처리 작업 스케줄러 (10_architecture §10, 필수요청사항: 빠르게 처리해야 하는 일은 Redis). 스케줄러는 Celery(beat) 하나이고 Redis가 중개자다.

- 하루 1회(settings jobs.daily_hour·daily_minute, 시간대 jobs.timezone) 불참 처리(no_show)와 보류 만료(자동 불합격)를 돌린다(`batch.jobs.run_daily`).
  원칙은 그대로다: 그래프가 기다리는 중이면 재개 신호만 보내고 상태는 노드가 바꾼다. 기간 값은 hiring_policy(DB) 한 곳, 상태 변경은 DB 트리거가 지킨다.
- 안내 메일(불합격·보류·불참)은 사람이 보낸다(안내 메일 탭). 보관 기한 뒤 삭제(delete_checkpoints)는 되돌릴 수 없어 자동 실행하지 않는다(OPEN-E6).
- 작업 결과에는 지원 건 번호·개수·오류 코드만 담는다(이름·연락처·점수·본문 없음). 모델(bge-m3 등)은 올리지 않는다(재개에는 필요 없다).
- 실행(Windows는 solo 풀): `celery -A interview_app.tasks worker --pool=solo -l info` 와 `celery -A interview_app.tasks beat -l info`
  지금 한 번 돌리려면: `python tools/run_jobs.py` (Celery 없이 같은 함수를 직접) 또는 `python tools/run_jobs.py --celery` (Redis 큐로 보내 worker가 처리).
"""
from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab

from interview_app.config import load_env, load_settings

load_env()
S = load_settings()
URL = os.environ.get("REDIS_URL") or S.get("redis.url")
DEV_DB = "postgresql://postgres:1234@127.0.0.1:5432/postgres"
app = Celery("interview", broker=URL, backend=URL)
app.conf.update(
    timezone=S.get("jobs.timezone"), enable_utc=False, task_serializer="json", result_serializer="json", accept_content=["json"],
    task_time_limit=S.get("jobs.task_time_limit_s"), result_expires=24 * 3600, broker_connection_retry_on_startup=True, worker_hijack_root_logger=False,
    beat_schedule={"daily-jobs": {"task": "interview.daily_jobs", "schedule": crontab(hour=S.get("jobs.daily_hour"), minute=S.get("jobs.daily_minute"))}},
)


def run_daily_jobs(rt) -> dict:
    """불참·보류 만료 처리 한 번. 반환은 작업별 {done: 처리 건수, flags: 오류 코드 목록}(개인정보 없음)."""
    from interview_app.batch import jobs as BJ
    screening, final = BJ.make_resumers(rt.settings, rt.s0, rt.posting)
    with rt.connect() as c:
        rep = BJ.run_daily(c, resume_screening=screening, resume_final=final)
    return {name: {"done": len(r.done), "flags": r.flags[:20]} for name, r in rep.items()}


@app.task(name="interview.daily_jobs")
def daily_jobs() -> dict:
    from interview_app.runtime import from_env
    with from_env(models=False, db_url=os.environ.get("DATABASE_URL") or DEV_DB).open() as rt:                       # tools/serve.py 와 같은 개발 DB 기본값
        return run_daily_jobs(rt)
