r"""처리 작업(불참·보류 만료)을 지금 한 번 돌린다.
  python tools/run_jobs.py              # Celery 없이 같은 함수를 직접 실행
  python tools/run_jobs.py --celery     # Redis 큐로 보내 worker 가 처리(worker 가 떠 있어야 함), 결과를 기다려 출력
출력에는 개수·오류 코드만 있다.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]

ap = argparse.ArgumentParser()
ap.add_argument("--celery", action="store_true")
ap.add_argument("--timeout", type=int, default=120)
a = ap.parse_args()
from interview_app import tasks  # noqa: E402

if a.celery:
    r = tasks.daily_jobs.delay()
    print("보냄:", r.id)
    print(json.dumps(r.get(timeout=a.timeout), ensure_ascii=False))
else:
    print(json.dumps(tasks.daily_jobs(), ensure_ascii=False))
