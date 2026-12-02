"""지원자 사이트와 관리자 사이트가 별개의 FastAPI 앱으로 나뉘었는지: 라우트가 섞이지 않고, 화면 파일도 따로이며, 합친 앱은 옛 주소를 그대로 받는다. S0_TEST_URL 필요."""
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from interview_app.config import load_settings
from interview_app.llm.providers import FakeProvider
from interview_app.llm.router import LLMRouter
from interview_app.runtime import Runtime
from interview_app.web.admin import create_admin_app
from interview_app.web.app import create_app
from interview_app.web.applicant import create_applicant_app
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
H = {"X-Staff": quote("담당관A")}
ADMIN_PREFIXES = ("/api/screening", "/api/invite", "/api/evaluate", "/api/report", "/api/applications", "/api/applicants", "/api/documents", "/api/coding", "/api/ai-reviews", "/api/ai-settings", "/api/policy", "/api/admin")
APPLICANT_PREFIXES = ("/api/apply", "/api/exam", "/api/interview", "/api/test")


@pytest.fixture
def rt(s0_db_url):
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="anthropic", model="x", is_onprem=False), onprem=FakeProvider(f, name="ollama", model="x", is_onprem=True))
    with Runtime(S, s0_db_url, router) as r:
        yield r


def paths(app):
    """앱이 가진 API 경로 전부(FastAPI가 라우터를 어떻게 품든 openapi에는 다 나온다)."""
    return list(app.openapi()["paths"])


def test_applicant_app_has_no_admin_routes(rt):
    app = create_applicant_app(rt)
    ps = [p for p in paths(app) if p.startswith("/api")]
    assert ps and not [p for p in ps if p.startswith(ADMIN_PREFIXES)]
    with TestClient(app) as c:
        assert c.get("/api/postings").status_code == 200
        assert c.get("/api/admin/postings", headers=H).status_code == 404
        assert c.get("/api/applications?posting_code=x", headers=H).status_code == 404
        assert c.post("/api/invite/1", headers=H).status_code == 404
        assert c.get("/healthz").json() == {"ok": True, "test_mode": False}


def test_admin_app_has_no_applicant_routes_and_needs_a_staff_name(rt):
    app = create_admin_app(rt, applicant_url="http://127.0.0.1:8000")
    ps = [p for p in paths(app) if p.startswith("/api")]
    assert ps and not [p for p in ps if p.startswith(APPLICANT_PREFIXES)]
    with TestClient(app) as c:
        assert c.get("/api/postings").status_code == 401
        assert c.get("/api/postings", headers=H).status_code == 200
        assert c.post("/api/exam/open", json={"token": "x"}).status_code == 404
        assert c.post("/api/apply").status_code == 404
        assert c.get("/api/config").json() == {"applicant_url": "http://127.0.0.1:8000", "test_mode": False}      # 운영 모드에는 시험 계정 바로 로그인이 없다


def test_each_site_serves_only_its_own_screens(rt):
    with TestClient(create_applicant_app(rt)) as a, TestClient(create_admin_app(rt)) as d:
        ia, ja = a.get("/").text, a.get("/static/app.js").text
        assert "정돌 테크" in ia and "담당관" not in ia and "새벽소프트" not in ia
        assert "X-Staff" not in ja and "/api/admin" not in ja and "postingsPage" not in ja
        idm, jd = d.get("/").text, d.get("/static/admin.js").text
        assert "정돌테크" in idm and "채용 관리" in idm and "채용 담당" in idm                  # 관리자 화면의 이름: 정돌테크 · 채용 관리(왼쪽 메뉴) · 채용 담당(상단 역할 표시)
        assert "X-Invite-Token" not in jd and "/api/exam" not in jd and "/api/apply" not in jd and "coding(" not in jd
        assert a.get("/shared/base.css").status_code == 200 and d.get("/shared/base.css").status_code == 200
        assert a.get("/static/admin.js").status_code == 404 and d.get("/static/app.js").status_code == 404


def test_combined_app_mounts_admin_and_keeps_the_old_addresses(rt):
    with TestClient(create_app(rt, test_mode=True)) as c:
        assert "지원" in c.get("/").text or "정돌 테크" in c.get("/").text
        assert c.get("/admin/").status_code == 200 and "채용 담당" in c.get("/admin/").text
        assert c.get("/admin/static/admin.js").status_code == 200 and c.get("/admin/shared/base.css").status_code == 200
        assert c.get("/admin/api/postings").status_code == 401
        assert c.get("/admin/api/postings", headers=H).status_code == 200
        assert c.get("/api/admin/postings", headers=H).status_code == 200          # 옛 주소(호환)
        assert c.get("/api/postings").status_code == 200
        assert c.get("/healthz").json() == {"ok": True, "test_mode": True}
