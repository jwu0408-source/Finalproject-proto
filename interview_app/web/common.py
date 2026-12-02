"""지원자 사이트와 관리자 사이트가 같이 쓰는 것: 그래프 판 불일치 처리, 헬스 체크, 정적 파일 연결.

두 사이트는 별개의 FastAPI 앱이다(applicant.py · admin.py). 흐름은 둘 다 Pipeline(코드 오케스트레이션)이 정하고, 화면은 RDB 뷰만 읽는다.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

STATIC = Path(__file__).resolve().parent / "static"
COMPANY = "정돌 테크"


def install_common(app: FastAPI, *, site: str, site_dir: str, test_mode: bool = False) -> None:
    """그래프 판 불일치(409), /healthz, 정적 파일(/static = 이 사이트, /shared = 공통 스타일), 첫 화면(/)."""
    from interview_app.s0.graph import GraphVersionMismatch as V0
    from interview_app.s1.graph import GraphVersionMismatch as V1
    from interview_app.s2.graph import GraphVersionMismatch as V2
    from interview_app.s3.graph import GraphVersionMismatch as V3
    from interview_app.s3.posting import GraphVersionMismatch as VP

    @app.exception_handler(V0)
    @app.exception_handler(V1)
    @app.exception_handler(V2)
    @app.exception_handler(V3)
    @app.exception_handler(VP)
    async def version_mismatch(_, exc):                                # 그래프 판이 바뀐 진행 중 건: 새 판으로 이어 갈 수 없어 멈추고 운영자에게 알린다
        return JSONResponse({"detail": "진행 중이던 건의 그래프 판이 달라 이어 갈 수 없습니다", "error": "GRAPH_VERSION_MISMATCH"}, status_code=409)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "test_mode": test_mode}

    @app.middleware("http")
    async def no_stale_static(request, call_next):             # 화면 파일(js·css·html)은 매번 서버에 새 것인지 물어보게 한다(고친 화면이 옛 캐시로 보이던 것)
        resp = await call_next(request)
        if request.url.path in ("/", "/shared/base.css") or request.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    root = STATIC / site_dir
    if root.exists():
        app.mount("/static", StaticFiles(directory=root), name="static")
        app.mount("/shared", StaticFiles(directory=STATIC / "shared"), name="shared")

        @app.get("/")
        def index():
            return FileResponse(root / "index.html")


def clean(out: dict | None) -> dict:
    """그래프 결과 중 화면에 필요한 것만(점수·내부 칸 제외). ⏸ 질문이 있으면 question으로."""
    out = out or {}
    q = None
    for it in out.get("__interrupt__") or []:
        v = getattr(it, "value", None)
        if isinstance(v, dict) and v.get("question"):
            q = {k: v.get(k) for k in ("item", "total", "kind", "kind_name", "question", "situation")}
    return {"question": q, "done": q is None and bool(out), "flags": out.get("flags", [])[-10:]}
