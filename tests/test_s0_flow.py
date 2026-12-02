"""S0 qualify → retrieve → score 를 실제 DB(0031)·가짜 LLM으로. S0_TEST_URL 필요.
검색은 임베딩 없이(벡터 대체 순위) 돈다. 실제 모델 점검은 별도(5단계 이후 PC 실측)."""
import json
import re

import pytest

from interview_app.config import load_settings
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s0.lab.qualify import run as run_hard_filter
from interview_app.s0.lab.retrieve import retrieve_for
from interview_app.s0.score import AuthStop, score_node
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
REQ = re.compile(r"^- (HRQ-[A-Z0-9-]+-R\d+) \[", re.M)
NEG = re.compile(r"(없습니다|없으며|없었|없다|않았|않습니다|않으며|못했|기재사항 없음)")


def resume_lines(prompt: str) -> list[str]:
    resume = prompt.split("## 지원자 이력서", 1)[1]
    found = (m.group(1).strip() for m in re.finditer(r"(?:담당역할|작업과정 및 성과|수행 직무|동기/목표): (.+)", resume))
    return list(dict.fromkeys(q for q in found if len(q) >= 8 and not NEG.search(q)))


def reply_hold(prompt: str) -> str:
    reqs = REQ.findall(prompt)
    return json.dumps({
        "similarity_opinion": [], "strength_summary": [], "preferred_items": [], "award_cert_opinion": [],
        "project_fit": None, "check_in_interview": ["프로젝트 역할을 확인해 볼 만합니다."],
        "requirements": [{"requirement_id": r, "label": "근거 없음", "candidate_quote": None, "source_field": "프로젝트",
                          "chunk_id": None, "reason": "이력서에 관련 서술이 보이지 않습니다."} for r in reqs],
        "overall_opinion": "강점은 뚜렷하지 않았고 확인할 점이 남았습니다.", "conclusion": "보류",
        "conclusion_reason": "근거가 모자라 판단을 미룹니다.", "conclusion_evidence": [], "no_evidence_docs": False})


def reply_not_recommend(prompt: str) -> str:
    reqs, quotes = REQ.findall(prompt), resume_lines(prompt)
    assert len(reqs) >= 2 and len(quotes) >= 2, "테스트 이력서에서 인용할 문장을 못 찾음"
    items = []
    for i, r in enumerate(reqs):
        if i < 2:
            items.append({"requirement_id": r, "label": "부족", "candidate_quote": quotes[i], "source_field": "프로젝트",
                          "chunk_id": None, "reason": "서술은 있으나 요구 수준에 미치지 못합니다."})
        else:
            items.append({"requirement_id": r, "label": "근거 없음", "candidate_quote": None, "source_field": "프로젝트",
                          "chunk_id": None, "reason": "관련 서술이 없습니다."})
    return json.dumps({
        "similarity_opinion": [], "strength_summary": [], "preferred_items": [], "award_cert_opinion": [],
        "project_fit": None, "check_in_interview": [], "requirements": items,
        "overall_opinion": "요건에 못 미치는 부분이 보입니다.", "conclusion": "비추천",
        "conclusion_reason": "필수 요건 일부가 요구 수준에 못 미칩니다.",
        "conclusion_evidence": [{"requirement_id": reqs[0], "candidate_quote": quotes[0]},
                                {"requirement_id": reqs[1], "candidate_quote": quotes[1]}], "no_evidence_docs": False})


def make_router(reply):
    ext = FakeProvider(reply, name="ext", model="fake-ext", is_onprem=False)
    on = FakeProvider(lambda p: "{}", name="on", model="fake-on", is_onprem=True)
    return LLMRouter(S, external=ext, onprem=on), ext, on


@pytest.fixture
def prepared(conn, new_app):
    def go(base="T01_kim"):
        app = new_app(base)
        run_hard_filter(conn)
        retrieve_for(conn, app)
        return app
    return go


def evaluation(conn, app):
    return conn.execute("""SELECT conclusion, verify_status, prompt_version, opinion FROM screening_evaluations
                           WHERE application_id=%s ORDER BY evaluation_id DESC LIMIT 1""", (app,)).fetchone()


def test_retrieve_keeps_evidence_to_tier_0_and_3_and_scopes_to_the_application(conn, prepared):
    app = prepared()
    tiers = {r[0] for r in conn.execute("""SELECT c.tier FROM resume_evidence e JOIN v_search_chunks c USING (chunk_id)
                                           WHERE e.application_id=%s AND e.chunk_id IS NOT NULL""", (app,))}
    assert tiers and tiers <= {0, 3}
    n = conn.execute("SELECT count(DISTINCT application_id) FROM resume_similarity WHERE application_id=%s", (app,)).fetchone()[0]
    assert n == 1


def test_hold_reply_is_saved_without_score_and_does_not_change_status(conn, prepared):
    app = prepared()
    router, ext, on = make_router(reply_hold)
    res = score_node(conn, router, app)
    assert res["status"] == "passed" and res["conclusion"] == "보류"
    concl, verify, ver, opinion = evaluation(conn, app)
    assert (concl, verify, ver) == ("hold", "passed", "screening_hr_v6")
    assert not [k for k in opinion if "score" in k or "점수" in k]
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "submitted"
    assert len(ext.calls) >= 1 and on.calls == []             # tier 0·3 근거만 → 외부 경로, 온프레미스 호출 없음


def test_not_recommend_needs_quotes_that_exist_in_the_resume(conn, prepared):
    app = prepared("T02_lee")
    res = score_node(conn, make_router(reply_not_recommend)[0], app)
    assert res["status"] == "passed" and res["conclusion"] == "비추천", res["flags"]
    quotes = [r[0] for r in conn.execute("""SELECT l.candidate_quote FROM screening_labels l JOIN screening_evaluations e
                                            USING (evaluation_id) WHERE e.application_id=%s AND l.candidate_quote IS NOT NULL""", (app,))]
    assert len(quotes) >= 2
    text = " ".join(r[0] or "" for r in conn.execute("SELECT process_result || ' ' || coalesce(role,'') FROM resume_projects p JOIN resumes r USING (resume_id) WHERE r.application_id=%s", (app,)))
    assert text                                               # 인용 존재 검사는 evaluate가 하고, 통과했다는 것이 여기서 확인됨


def test_fabricated_quote_is_refused_and_conclusion_becomes_hold(conn, prepared):
    app = prepared()

    def fake_quote(prompt):
        d = json.loads(reply_not_recommend(prompt))
        d["conclusion_evidence"][0]["candidate_quote"] = "이력서에 전혀 없는 지어낸 문장입니다."
        return json.dumps(d)

    res = score_node(conn, make_router(fake_quote)[0], app)
    assert res["status"] == "passed" and res["conclusion"] == "보류"           # 자동 보류 (CONCLUSION_DOWNGRADED)
    assert "CONCLUSION_DOWNGRADED" in res["flags"]
    assert evaluation(conn, app)[0] == "hold"


def test_garbage_reply_is_failed_with_null_conclusion_not_a_crash(conn, prepared):
    app = prepared()
    res = score_node(conn, make_router(lambda p: "이건 JSON이 아닙니다")[0], app)
    assert res["status"] == "failed" and res["conclusion"] is None
    concl, verify, *_ = evaluation(conn, app)
    assert concl is None and verify == "failed"               # '자동 정리 실패': 담당자가 원문으로 판단


def test_llm_outage_is_failed_not_exception(conn, prepared):
    app = prepared()
    res = score_node(conn, make_router(lambda p: (_ for _ in ()).throw(LLMError("down")))[0], app)
    assert res["status"] == "failed" and res["conclusion"] is None


def test_auth_error_stops(conn, prepared):
    app = prepared()
    with pytest.raises(AuthStop):
        score_node(conn, make_router(lambda p: (_ for _ in ()).throw(AuthError("401")))[0], app)


def test_no_consent_never_reaches_the_external_provider(conn, prepared):
    app = prepared()
    router, ext, on = make_router(reply_hold)
    on._replies = reply_hold
    score_node(conn, router, app, consent_overseas=False)
    assert ext.calls == [] and len(on.calls) >= 1


def test_loading_and_screening_after_apply_until_are_not_blocked_by_the_resume_edit_guard(conn, prepared):
    """0034: 지원서 수정 마감 검사(resumes_edit_guard)는 resumes.updated_at 을 갱신하는 수정에만 걸린다.
    접수 마감(apply_until)이 지난 뒤의 적재(INSERT)·1차 일괄 평가(검색·저장)는 그대로 돌고, updated_at 은 건드리지 않는다."""
    conn.execute("UPDATE job_postings SET apply_until = now() - interval '1 day' WHERE posting_code = 'JP-BE-01'")
    conn.commit()
    try:
        app = prepared()                                    # 마감 뒤 적재(이력서·항목·검색 후보) + 하드 필터 + 검색
        router, ext, on = make_router(reply_hold)
        res = score_node(conn, router, app)                 # 1차 평가 저장
        assert res["status"] == "passed"
        assert conn.execute("SELECT resume_editable(%s)", (app,)).fetchone() == (False,)        # 사람의 수정은 닫혀 있다
        assert conn.execute("SELECT updated_at FROM resumes WHERE application_id=%s", (app,)).fetchone() == (None,)   # 시스템 작업은 수정 시각을 남기지 않는다
    finally:
        conn.execute("UPDATE job_postings SET apply_until = NULL WHERE posting_code = 'JP-BE-01'")
        conn.commit()


def test_resume_edits_close_once_the_first_screening_has_started(conn, prepared):
    """0034: 1차 평가가 시작되면(평가 행이 생기면) 지원자 수정 경로는 닫힌다 — 평가 근거·인용이 바뀐 글을 가리키지 않게."""
    import psycopg
    app = prepared()
    assert conn.execute("SELECT resume_editable(%s)", (app,)).fetchone() == (True,)
    router, ext, on = make_router(reply_hold)
    score_node(conn, router, app)
    assert conn.execute("SELECT resume_editable(%s)", (app,)).fetchone() == (False,)
    with pytest.raises(psycopg.errors.Error, match="RESUME_EDIT_CLOSED"):
        with conn.transaction():
            conn.execute("SET LOCAL interview.actor = 'applicant'")
            conn.execute("UPDATE resume_essays SET body = '고침' WHERE resume_id = (SELECT resume_id FROM resumes WHERE application_id = %s)", (app,))
