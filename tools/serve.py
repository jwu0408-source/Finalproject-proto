"""웹 서버 실행 (FastAPI + 화면).
  python tools/serve.py --db postgresql://postgres:1234@127.0.0.1:5432/postgres [--site both|applicant|admin|practice] [--port 8000] [--test-mode] [--no-models]
- --site both(기본): 지원자 사이트를 /에, 관리자 사이트를 /admin/에 붙인 한 서버(개발·시험용).
- --site practice: 연습용 사이트만(DB·모델·로그인 없이 뜬다, 아무것도 저장하지 않음).
- --site applicant: 지원자 사이트만. --site admin: 관리자 사이트만(--applicant-url로 응시 링크 주소를 준다). 둘을 따로 띄울 때는 포트를 다르게 준다.
- 외부 API 키(.env)는 읽기만 하고 출력하지 않는다. 체크포인트는 같은 DB의 PostgresSaver.
- --test-mode: 코딩 모범 답안·화상 예시 답변 보기를 연다(시험용, 운영에서는 끈다).
- --no-models: bge-m3·재정렬·음성 인식 모델을 올리지 않는다(음성 면접 불가)(빠르게 뜨지만 접수 때 벡터가 없고 검색이 대체 순위로 간다).
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("DATABASE_URL") or "postgresql://postgres:1234@127.0.0.1:5432/postgres")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--site", choices=["both", "applicant", "admin", "practice"], default="both")
    ap.add_argument("--applicant-url", default="", help="관리자 사이트가 응시 링크를 만들 때 쓰는 지원자 사이트 주소(예: http://127.0.0.1:8000)")
    ap.add_argument("--test-mode", action="store_true")
    ap.add_argument("--no-models", action="store_true")
    a = ap.parse_args()

    import uvicorn
    if a.site == "practice":                                         # DB·모델 없이 뜬다
        from interview_app.web.practice import create_practice_app
        print(f"서버 시작 http://{a.host}:{a.port}  (practice)")
        uvicorn.run(create_practice_app(), host=a.host, port=a.port, log_level="info")
        return
    from interview_app.runtime import from_env
    from interview_app.web.admin import create_admin_app
    from interview_app.web.app import create_app
    from interview_app.web.applicant import create_applicant_app

    rt = from_env(models=not a.no_models, db_url=a.db).open()
    if rt.stt is not None and a.site in ("applicant", "both"):                  # 음성 인식 모델은 서버가 뜬 뒤 바로 올려 둔다(첫 답변이 모델 로딩을 기다리지 않게)
        import threading

        def _warm():
            try:
                print("음성 인식 모델 준비:", rt.stt.warm_up(), flush=True)
            except Exception as e:                                               # noqa: BLE001  못 올려도 서버는 뜬다(답변 때 nostt로 넘어간다)
                print("음성 인식 모델을 올리지 못했습니다:", type(e).__name__, e, flush=True)
        threading.Thread(target=_warm, daemon=True).start()
    print(f"서버 시작 http://{a.host}:{a.port}  ({a.site}, 시험 모드 {'켜짐' if a.test_mode else '꺼짐'})" + ("  관리자: /admin/" if a.site == "both" else ""))
    try:
        app = (create_app(rt, test_mode=a.test_mode) if a.site == "both"
               else create_applicant_app(rt, test_mode=a.test_mode) if a.site == "applicant"
               else create_admin_app(rt, applicant_url=a.applicant_url, test_mode=a.test_mode))
        uvicorn.run(app, host=a.host, port=a.port, log_level="info")
    finally:
        rt.close()


if __name__ == "__main__":
    main()
