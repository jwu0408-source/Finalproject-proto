"""공고 만들기·게시 (ADM-020): create_posting 한 함수, HRQ는 기존 문서 선택만, open 전 검사, 지원자 생기면 잠김, 허용 값은 DB에서. S0_TEST_URL 필요."""
import re
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from interview_app import postings as PS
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
ROOT = Path(__file__).resolve().parents[1]
BASE = dict(title="백엔드 플랫폼 개발(시험)", job_family="BE", career_level="주니어", min_relevant_months=24, max_relevant_months=59, required_langs=["python"],
            hrq_doc="HRQ-BE-TKT", topic="TKT", headcount=2)


@pytest.fixture
def rt(s0_db_url):
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="anthropic", model="x", is_onprem=False), onprem=FakeProvider(f, name="ollama", model="x", is_onprem=True))
    with Runtime(S, s0_db_url, router) as r:
        yield r


@pytest.fixture
def made(rt):
    """만든 공고 코드를 모아 두었다가 지운다(지원 건이 붙은 것은 지원 건부터)."""
    codes: list[str] = []
    yield codes
    with rt.connect() as c:
        for code in codes:
            c.execute("DELETE FROM applications WHERE posting_code=%s", (code,))
            c.execute("DELETE FROM job_postings WHERE posting_code=%s", (code,))
        c.commit()


def future(c, days):
    return c.execute("SELECT now() + make_interval(days => %s)", (days,)).fetchone()[0]


def test_create_posting_is_the_only_creation_path_and_makes_a_draft_with_a_source(rt, made):
    src = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "interview_app").rglob("*.py"))
    assert len(re.findall(r"INSERT INTO job_postings", src)) == 1                           # 공고를 만드는 SQL은 postings.create_posting 안의 하나뿐(f-string 한 곳)
    with rt.connect() as c:
        code = PS.create_posting(c, source="manual", **BASE)
        made.append(code)
        assert c.execute("SELECT status, source, hrq_doc FROM job_postings WHERE posting_code=%s", (code,)).fetchone() == ("draft", "manual", "HRQ-BE-TKT")
        agent = PS.create_posting(c, source="doc_agent", **BASE)
        made.append(agent)
        assert c.execute("SELECT source, status FROM job_postings WHERE posting_code=%s", (agent,)).fetchone() == ("doc_agent", "draft")
        assert code != agent and re.fullmatch(r"JP-BE-\d{2,}", code)
        with pytest.raises(PS.PostingError) as e:
            PS.create_posting(c, source="web", **BASE)                                       # source는 manual | doc_agent 만
        assert e.value.code == "SOURCE_INVALID"


def test_hrq_must_be_attached_and_only_an_existing_corpus_document_can_be_chosen(rt, made):
    with rt.connect() as c:
        for bad, code in (("", "HRQ_REQUIRED"), ("HRQ-NOPE-XX", "HRQ_NOT_FOUND"), ("CRT-JDC-BE", "HRQ_NOT_FOUND")):          # 요건 직접 입력·다른 문서·없는 ID 모두 거절
            with pytest.raises(PS.PostingError) as e:
                PS.create_posting(c, source="manual", **{**BASE, "hrq_doc": bad})
            assert e.value.code == code, bad
        n = c.execute("SELECT count(*) FROM company_docs").fetchone()[0]
        PS.create_posting(c, source="manual", **BASE)
        assert c.execute("SELECT count(*) FROM company_docs").fetchone()[0] == n             # 공고 만들기는 코퍼스에 문서를 넣지 않는다
        made.append(c.execute("SELECT max(posting_code) FROM job_postings WHERE posting_code ~ '^JP-BE-[0-9]+$' AND source='manual' AND status='draft'").fetchone()[0])
        assert {d["doc_id"] for d in PS.hrq_docs(c)} >= {"HRQ-BE-TKT", "HRQ-AI-MED"}


def test_publish_is_blocked_with_every_reason_until_the_checks_pass(rt, made):
    with rt.connect() as c:
        code = PS.create_posting(c, source="manual", **{**BASE, "headcount": None, "topic": None})
        made.append(code)
        with pytest.raises(PS.PostingError) as e:
            PS.publish_posting(c, code)
        assert e.value.code == "POSTING_NOT_READY"
        why = " ".join(e.value.reasons)
        assert "접수 마감" in why and "모집 인원" in why and "제품 코드" in why                  # 한꺼번에 이유를 모두 보여 준다
        assert c.execute("SELECT status FROM job_postings WHERE posting_code=%s", (code,)).fetchone() == ("draft",)
        PS.update_posting(c, code, headcount=2, topic="TKT", apply_until=future(c, 5), close_at=future(c, 20))
        assert PS.readiness(c, code) == []
        PS.publish_posting(c, code)
        assert c.execute("SELECT status FROM job_postings WHERE posting_code=%s", (code,)).fetchone() == ("open",)
        with pytest.raises(PS.PostingError) as e2:
            PS.publish_posting(c, code)                                                         # 이미 게시됨
        assert e2.value.code == "NOT_DRAFT"


def test_readiness_checks_hrq_department_level_requirements_jd_and_topic_list(rt, made, monkeypatch):
    with rt.connect() as c:
        mismatch = PS.create_posting(c, source="manual", **{**BASE, "hrq_doc": "HRQ-AI-MED", "topic": "MED"})                 # 직군 BE 에 AI 부서 HRQ
        made.append(mismatch)
        assert any("부서" in r for r in PS.readiness(c, mismatch))
        ok = PS.create_posting(c, source="manual", **{**BASE, "apply_until": future(c, 5)})
        made.append(ok)
        assert PS.readiness(c, ok) == []
        monkeypatch.setattr(PS, "_req_levels", lambda conn, hrq: {"주니어": 0, "시니어": 2})                                       # 공고 레벨(주니어)에 필수 요건이 없음
        why = PS.readiness(c, ok)
        assert any("레벨(주니어)" in r and "필수 요건" in r for r in why)
        monkeypatch.setattr(PS, "_req_levels", lambda conn, hrq: {"주니어": 2, "시니어": 0})                                       # 문서가 다루는 다른 레벨(시니어)에 필수 요건이 없음
        assert any("레벨(시니어)" in r for r in PS.readiness(c, ok))
        monkeypatch.setattr(PS, "_req_levels", lambda conn, hrq: {})
        assert any("요건 항목" in r for r in PS.readiness(c, ok))
        monkeypatch.undo()
        fe = PS.create_posting(c, source="manual", **{**BASE, "job_family": "FE"})                                                # 직군 JD(CRT-JDC-FE)가 없으면 막는다(되돌려지는 트랜잭션 안에서 지워 본다)
        made.append(fe)
        assert not any("CRT-JDC-FE" in r for r in PS.readiness(c, fe))
        with c.transaction(force_rollback=True):
            c.execute("DELETE FROM company_docs WHERE doc_id = 'CRT-JDC-FE'")
            assert any("CRT-JDC-FE" in r for r in PS.readiness(c, fe))


def test_allowed_values_come_from_the_db_check_lists_not_from_code(rt):
    with rt.connect() as c:
        av = PS.allowed_values(c)
        chk = " ".join(d for (d,) in c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='job_postings'::regclass AND contype='c'"))
    assert av["topics"] and all(f"'{t}'" in chk for t in av["topics"]) and set(av["levels"]) >= {"신입", "주니어", "시니어"} and set(av["langs"]) >= {"python", "java"}
    src = (ROOT / "interview_app" / "postings.py").read_text(encoding="utf-8")
    assert "'MED'" not in src and "'TKT'" not in src and '"신입"' not in src                                               # 제품 코드·레벨 목록을 코드에 적지 않는다
    with rt.connect() as c:
        with pytest.raises(PS.PostingError) as e:
            PS.create_posting(c, source="manual", **{**BASE, "topic": "NOPE"})
        assert e.value.code == "TOPIC_NOT_ALLOWED"
        with pytest.raises(PS.PostingError) as e:
            PS.create_posting(c, source="manual", **{**BASE, "career_level": "인턴"})
        assert e.value.code == "LEVEL_NOT_ALLOWED"


def test_fields_lock_once_applicants_exist_but_title_and_dates_stay_editable(rt, made, new_app):
    with rt.connect() as c:
        code = PS.create_posting(c, source="manual", **BASE)
        made.append(code)
        PS.update_posting(c, code, career_level="시니어", min_relevant_months=60, max_relevant_months=None)           # 지원자 전에는 고칠 수 있다
    new_app("T01_kim", posting=code)
    with rt.connect() as c:
        for field, value in (("career_level", "주니어"), ("required_langs", ["java"]), ("hrq_doc", "HRQ-AI-MED"), ("topic", "MED"), ("job_family", "AI")):
            with pytest.raises(PS.PostingError) as e:
                PS.update_posting(c, code, **{field: value})
            assert e.value.code == "POSTING_LOCKED", field
        PS.update_posting(c, code, title="제목은 계속 고칠 수 있다", headcount=3)
        assert c.execute("SELECT title, headcount FROM job_postings WHERE posting_code=%s", (code,)).fetchone() == ("제목은 계속 고칠 수 있다", 3)


def test_admin_api_creates_a_manual_draft_blocks_publish_with_reasons_and_opens_it(rt, made):
    with TestClient(create_admin_app(rt)) as admin, TestClient(create_applicant_app(rt)) as applicant:
        body = {k: v for k, v in BASE.items() if k not in ("headcount",)}
        assert admin.post("/api/postings", json=body).status_code == 401                          # 담당관 이름 필요
        opts = admin.get("/api/posting-options", headers=H).json()
        assert "HRQ-BE-TKT" in {d["doc_id"] for d in opts["hrq_docs"]} and opts["topics"] and opts["job_families"]
        r = admin.post("/api/postings", headers=H, json={**body, "source": "doc_agent"})           # 화면이 source를 보내도 manual로 기록된다
        assert r.status_code == 200 and r.json()["status"] == "draft", r.text
        code = r.json()["posting_code"]
        made.append(code)
        with rt.connect() as c:
            assert c.execute("SELECT source FROM job_postings WHERE posting_code=%s", (code,)).fetchone() == ("manual",)
        bad = admin.post("/api/postings", headers=H, json={**body, "hrq_doc": "HRQ-NOPE-XX"})
        assert bad.status_code == 400 and bad.json()["error"] == "HRQ_NOT_FOUND"
        blocked = admin.post(f"/api/postings/{code}/publish", headers=H)
        assert blocked.status_code == 409 and blocked.json()["error"] == "POSTING_NOT_READY" and len(blocked.json()["reasons"]) >= 2      # 이유 목록(접수 마감·모집 인원)
        detail = admin.get(f"/api/posting-admin/{code}", headers=H).json()
        assert detail["status"] == "draft" and detail["not_ready_reasons"] and detail["source"] == "manual"
        assert code not in {x["posting_code"] for x in applicant.get("/api/postings?all=1").json()["items"]}                              # 초안은 지원자에게 안 보인다
        assert admin.put(f"/api/postings/{code}", headers=H, json={"headcount": 2, "apply_until": "2999-01-01T00:00:00+09:00", "close_at": "2999-02-01T00:00:00+09:00"}).status_code == 200
        assert admin.post(f"/api/postings/{code}/publish", headers=H).status_code == 200
        items = {x["posting_code"]: x["phase"] for x in applicant.get("/api/postings?all=1").json()["items"]}
        assert items[code] == "open"                                                                                                      # 게시되면 접수 중으로 보인다
        listed = {x["posting_code"]: x for x in admin.get("/api/posting-admin", headers=H).json()}
        assert listed[code]["status"] == "open" and listed[code]["source"] == "manual"
