"""FastAPI 웹 (6단계) — 지원자 사이트(applicant.py)와 관리자 사이트(admin.py)는 별개의 FastAPI 앱이다.

- 따로 띄우기: create_applicant_app(rt) · create_admin_app(rt, applicant_url=...) (tools/serve.py --site applicant|admin).
- 합쳐 띄우기(create_app): 지원자 사이트를 루트에, 관리자 사이트를 "/admin"에 붙인다. 개발·시험용.
  옛 주소 "/api/admin/..."도 그대로 받는다(같은 라우터를 한 번 더 붙인 호환 경로, 새 화면은 쓰지 않는다).
- 흐름은 Pipeline(코드 오케스트레이션)이 정하고, 화면은 RDB 뷰만 읽는다(체크포인트를 읽지 않음).
"""
from __future__ import annotations

from fastapi import FastAPI

from interview_app.pipeline import Pipeline
from interview_app.runtime import Runtime
from interview_app.web.admin import admin_router, create_admin_app
from interview_app.web.applicant import applicant_router, create_applicant_app

__all__ = ["create_app", "create_applicant_app", "create_admin_app"]


def create_app(rt: Runtime, *, test_mode: bool = False) -> FastAPI:
    P = Pipeline(rt)
    app = create_applicant_app(rt, test_mode=test_mode, pipeline=P)
    app.include_router(admin_router(P, test_mode), prefix="/api/admin")          # 옛 주소 호환(합친 앱에서만)
    app.mount("/admin", create_admin_app(rt, pipeline=P, test_mode=test_mode))
    return app
