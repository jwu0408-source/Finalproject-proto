"""화면 확장 1단계의 API: 공고 4상태·접수 가드, 관리자 읽기 목록, 정책 값은 DB에서, 상태를 바꾸는 '확정' 라우트가 없음. S0_TEST_URL 필요."""
import json
import time
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from interview_app.config import load_settings
from interview_app.llm.providers import FakeProvider
from interview_app.llm.router import LLMRouter
from interview_app.runtime import Runtime
from interview_app.web.admin import create_admin_app
from interview_app.web.applicant import create_applicant_app
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
H = {"X-Staff": quote("담당관A")}
FORBIDDEN = ("score", "tech_score", "q3_scaled", "conclusion", "grade", "evidence", "ref_python", "solution")      # 지원자 응답 JSON에 나오면 안 되는 칸


@pytest.fixture
def rt(s0_db_url):
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="anthropic", model="x", is_onprem=False), onprem=FakeProvider(f, name="ollama", model="x", is_onprem=True))
    with Runtime(S, s0_db_url, router) as r:
        yield r


@pytest.fixture
def phases(rt):
    """접수 중·접수 예정·서류 심사 중·지난 공고 네 개를 만들고 끝나면 지운다(지원자가 없는 임시 공고)."""
    tag = f"JP-T{int(time.time() * 1000) % 10**8}"
    codes = {k: f"{tag}{k[0].upper()}" for k in ("open", "upcoming", "screening", "past")}
    cols = "job_family, title, career_level, min_relevant_months, max_relevant_months, required_langs, topic, hrq_doc, headcount"
    with rt.connect() as c:
        for k, code in codes.items():
            c.execute(f"""INSERT INTO job_postings (posting_code, {cols}, status, opens_at, apply_until)
                          SELECT %s, {cols}, %s, %s, %s FROM job_postings WHERE posting_code = 'JP-BE-01'""",
                      (code, "closed" if k == "past" else "open",
                       "2999-01-01" if k == "upcoming" else None,
                       "2999-01-01" if k == "open" else ("2000-01-01" if k == "screening" else None)))
        c.commit()
    yield codes
    with rt.connect() as c:
        c.execute("DELETE FROM job_postings WHERE posting_code = ANY(%s)", (list(codes.values()),))
        c.commit()


def test_postings_have_four_phases_and_apply_is_only_for_open_ones(rt, phases):
    with TestClient(create_applicant_app(rt)) as c:
        items = {x["posting_code"]: x["phase"] for x in c.get("/api/postings?all=1").json()["items"]}
        assert {k: items[v] for k, v in phases.items()} == {"open": "open", "upcoming": "upcoming", "screening": "screening", "past": "past"}
        default = {x["posting_code"] for x in c.get("/api/postings").json()["items"]}
        assert phases["open"] in default and not {phases["upcoming"], phases["screening"], phases["past"]} & default     # 기본 목록은 접수 중만(옛 동작)
        for k in ("upcoming", "screening", "past"):                                                                       # 접수 중이 아니면 지원을 거절(파일을 읽기 전에)
            r = c.post("/api/apply", data={"posting_code": phases[k]}, files={"file": ("a.pdf", b"%PDF", "application/pdf")})
            assert r.status_code == 409 and r.json()["error"] == "POSTING_NOT_OPEN"
        assert "draft" not in json.dumps(c.get("/api/postings?all=1").json())


def test_policy_values_come_from_the_db_not_from_code(rt):
    with TestClient(create_admin_app(rt)) as c:
        base = c.get("/api/policy", headers=H).json()
        with rt.connect() as conn:
            assert base["hold_days"] == conn.execute("SELECT hold_days FROM hiring_policy WHERE id=1").fetchone()[0]
            chk = [d for (d,) in conn.execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='job_postings'::regclass AND contype='c'""") if "topic = ANY" in d]
        assert chk and all(f"'{t}'" in chk[0] for t in base["topics"]) and len(base["topics"]) >= 3                    # 제품 코드 = DB CHECK 목록
        with rt.connect() as conn:                                                                                        # 값을 바꾸면 화면 값도 바뀐다
            old = conn.execute("SELECT hold_days FROM hiring_policy WHERE id=1").fetchone()[0]
            conn.execute("UPDATE hiring_policy SET hold_days=%s WHERE id=1", (old + 2,)); conn.commit()
        try:
            assert c.get("/api/policy", headers=H).json()["hold_days"] == old + 2
        finally:
            with rt.connect() as conn:
                conn.execute("UPDATE hiring_policy SET hold_days=%s WHERE id=1", (old,)); conn.commit()
        assert {g["grade"] for g in base["gate_coding"]} >= {"L1", "L5"}                                                # gate도 DB 값


def test_admin_list_apis_answer_and_have_no_state_changing_confirm_route(rt, phases):
    code = phases["open"]
    with TestClient(create_admin_app(rt)) as c:
        for path in ("applicants", "documents", "coding", "ai-reviews"):
            r = c.get(f"/api/{path}?posting_code={code}", headers=H)
            assert r.status_code == 200 and r.json() == [], path
            assert c.get(f"/api/{path}?posting_code={code}").status_code == 401                                          # 담당관 이름 필요
        s = c.get(f"/api/ai-settings?posting_code={code}", headers=H).json()
        assert s["locked"] is False and s["max_items"] == S.get("interview.max_items") and s["max_path_sum"] == S.get("interview.max_path_sum")
        paths = c.get("/api/openapi.json").json()["paths"]
        assert not [p for p in paths if "confirm" in p]                                                                  # '면접 결과 확인(확정)' 같은 승인 라우트 없음
        for p in ("/api/applicants", "/api/documents", "/api/coding", "/api/ai-reviews", "/api/ai-reviews/{app_id}/turns", "/api/ai-settings", "/api/policy"):
            assert set(paths[p]) == {"get"}, p                                                                          # 읽기 전용


def test_applicant_pages_never_mention_scores_and_admin_pages_have_no_total_score_column(rt):
    with TestClient(create_applicant_app(rt)) as a, TestClient(create_admin_app(rt)) as d:
        js = a.get("/static/app.js").text
        assert "tech_score" not in js and "q3_scaled" not in js and "conclusion" not in js
        for w in FORBIDDEN[:3]:
            assert w not in json.dumps(a.get("/api/postings?all=1").json())
        adm = d.get("/static/admin.js").text
        assert "종합 점수·과락 열은 없습니다" in adm and "과락</th>" not in adm and "종합</th>" not in adm
        assert "POLICY.hold_days" in adm                                                                                   # 보류 일수는 서버 값
        assert "3일" not in adm and "3일" not in js                                                                       # 보류 일수를 화면에 적지 않음
