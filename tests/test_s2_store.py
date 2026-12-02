"""S2 저장(DB 0024·0033): 세션·문항·근거·평가·결과·LLM 감사. 실제 DB. S0_TEST_URL 필요."""
import psycopg
import pytest

from interview_app.config import load_settings
from interview_app.s0.decide import save_decision
from interview_app.s0.invite import issue_invite, start_with_token
from interview_app.s0.schemas import HrDecision
from interview_app.s2 import rules as R
from interview_app.s2 import store as ST
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
CV = "s0test"


@pytest.fixture
def coding_app(conn, new_app):
    def make(base="T01_kim"):
        app = new_app(base)
        assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
        conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        start_with_token(conn, issue_invite(conn, app, "담당관A"), str(app), "t")
        return app
    return make


def session(conn, app):
    return ST.create_session(conn, S, app, thread_id=f"t{app}", corpus_version=CV, start_band="중", band_source="coding_result",
                             topic_order=["MED", "DRN"], consent_api=True, q1_source="handoff")


def chunk(conn, tier, like="PRJ-%"):
    return conn.execute("SELECT chunk_id FROM chunk_versions WHERE corpus_version=%s AND tier=%s AND chunk_id LIKE %s ORDER BY chunk_id LIMIT 1",
                        (CV, tier, like)).fetchone()[0]


def tech(item, kind, total, **kw):
    ev = {"total": total, "scores": {"accuracy": 20}, "parse_error": total is None and not kw.pop("skipped", False),
          "ce_answer_relevance": 0.8, "card_ids": [], "strengths": [], "weaknesses": []}
    return {"item": item, "kind": kind, "track": "tech", "topic": "MED", "band": "중", "band_wanted": "중", "question": f"질문 {item}",
            "answer": "답변", "status_db": "ok", "min_tier": kw.pop("min_tier", 3), "evidence_ids": kw.pop("ev", []), "meta": kw.pop("meta", {}),
            "eval": ev, **kw}


def test_session_is_one_per_application_and_needs_coding_status(conn, new_app, coding_app):
    early = new_app()                                                         # submitted 상태
    with pytest.raises(psycopg.errors.Error) as e:
        session(conn, early)
    assert "INTERVIEW_SESSION_STATUS" in str(e.value)
    app = coding_app()
    sid = session(conn, app)
    assert session(conn, app) == sid                                          # 재개해도 같은 세션
    assert conn.execute("SELECT count(*) FROM interview_session WHERE application_id=%s", (app,)).fetchone()[0] == 1
    snap = conn.execute("SELECT settings FROM interview_session WHERE session_id=%s", (sid,)).fetchone()[0]
    assert snap["max_items"] == 10 and snap["branch"]["deep"] == 45


def test_turn_save_is_idempotent_and_saves_evidence_and_eval(conn, coding_app):
    app = coding_app()
    sid = session(conn, app)
    t = tech(3, "main", 82, ev=[chunk(conn, 3)])
    ST.save_turn(conn, sid, CV, t)
    ST.save_turn(conn, sid, CV, {**t, "answer": "고친 답변"})
    assert conn.execute("SELECT count(*) FROM interview_turn WHERE session_id=%s", (sid,)).fetchone()[0] == 1
    assert conn.execute("SELECT answer FROM interview_turn WHERE session_id=%s", (sid,)).fetchone()[0] == "고친 답변"
    assert conn.execute("SELECT count(*), max(role) FROM interview_evidence WHERE session_id=%s", (sid,)).fetchone() == (1, "question")
    assert conn.execute("SELECT total FROM interview_eval WHERE session_id=%s", (sid,)).fetchone()[0] == 82


def test_confidential_evidence_cannot_ride_on_an_external_route(conn, coding_app):
    app = coding_app()
    sid = session(conn, app)
    t2 = chunk(conn, 2, "INC-%")
    with pytest.raises(psycopg.errors.Error) as e:
        ST.save_turn(conn, sid, CV, tech(3, "f1", 70, ev=[t2], min_tier=3))   # tier 2 근거인데 min_tier 3 (외부 경로)
    assert "EVIDENCE_ROUTE" in str(e.value)
    ST.save_turn(conn, sid, CV, tech(3, "f1", 70, ev=[t2], min_tier=2))        # 온프레미스 경로면 저장됨


def test_retry_and_supplementary_turn_shapes(conn, coding_app):
    app = coding_app()
    sid = session(conn, app)
    ST.save_turn(conn, sid, CV, tech(3, "main", 30))
    ST.save_turn(conn, sid, CV, tech(4, "retry", 60, retry_of_item=3, meta={"retry_reason": "low", "retry_mode": "lower_band", "retry_of": "main"}))
    main = tech(5, "main", None)
    ST.save_turn(conn, sid, CV, main)                                          # 평가 실패
    ST.save_turn(conn, sid, CV, tech(6, "supp", 75, supp_of=5), by_item={5: main})
    rows = conn.execute("SELECT item, kind, depth, retry_of, supp_of, retry_reason FROM interview_turn WHERE session_id=%s ORDER BY item", (sid,)).fetchall()
    assert rows == [(3, "main", 0, None, None, None), (4, "retry", 0, 3, None, "low"), (5, "main", 0, None, None, None), (6, "supp", 0, None, 5, None)]
    with pytest.raises(psycopg.errors.Error):                                  # supp는 supp_of 필수
        ST.save_turn(conn, sid, CV, {**tech(7, "supp", 70), "supp_of": None})


def test_retry_without_reason_is_refused(conn, coding_app):
    app = coding_app()
    sid = session(conn, app)
    ST.save_turn(conn, sid, CV, tech(3, "main", 30))
    with pytest.raises(psycopg.errors.Error):
        ST.save_turn(conn, sid, CV, tech(4, "retry", 60, retry_of_item=3, meta={}))


def test_result_with_provisional_reason_and_recommendation_mapping(conn, coding_app):
    app = coding_app()
    sid = session(conn, app)
    sc = R.tech_score([tech(3, "main", None), tech(4, "main", 80)], S)
    ST.save_result(conn, sid, {"score": sc, "report": {"recommendation": "추가 면접 필요", "reason": "r"}, "final_route": "safe",
                               "report_model": "m", "report_prompt_version": "v"})
    ST.save_result(conn, sid, {"score": sc, "report": {"recommendation": "합격 추천"}, "final_route": "safe"})           # 덮어씀
    row = conn.execute("SELECT tech_score, ref_sum, recommendation, provisional, provisional_reason FROM interview_result WHERE session_id=%s", (sid,)).fetchone()
    assert row[2] == "recommend" and row[3] is True and "3번" in row[4] and float(row[1]) == 10.1
    assert conn.execute("SELECT count(*) FROM interview_result WHERE session_id=%s", (sid,)).fetchone()[0] == 1


def test_complete_result_is_not_provisional(conn, coding_app):
    app = coding_app()
    sid = session(conn, app)
    sc = R.tech_score([tech(3, "main", 80)], S)
    ST.save_result(conn, sid, {"score": sc, "report": {}, "final_route": "safe"})
    assert conn.execute("SELECT provisional, provisional_reason FROM interview_result WHERE session_id=%s", (sid,)).fetchone() == (False, None)


def test_llm_audit_rows_never_show_confidential_calls_leaving_onprem(conn, coding_app):
    app = coding_app()
    sid = session(conn, app)
    n = ST.log_llm_calls(conn, sid, [{"provider": "ollama", "model": "qwen3.5:4b", "min_tier": 1, "purpose": "gen:f2", "seconds": 1.2, "attempt": 2},
                                     {"provider": "anthropic", "model": "claude-sonnet-5-5", "min_tier": 3, "purpose": "gen:main", "seconds": 4.0}])
    assert n == 2
    assert conn.execute("SELECT count(*) FROM v_interview_confidential_external WHERE session_id=%s", (sid,)).fetchone()[0] == 0
    ST.log_llm_calls(conn, sid, [{"provider": "anthropic", "model": "m", "min_tier": 2, "purpose": "BAD", "seconds": 0}])
    assert conn.execute("SELECT count(*) FROM v_interview_confidential_external WHERE session_id=%s", (sid,)).fetchone()[0] == 1   # 감사로 잡힘


def test_card_doc_ids_are_saved_as_the_pinned_chunk_ids(conn, coding_app):
    """카드는 문서 id(CRT-CARD-..)로 들고 다니지만 근거 표는 판의 청크 id만 받는다 — 실제 면접에서 마지막 문항 저장이 외래 키 오류로 실패했던 것."""
    doc, cid = conn.execute("SELECT doc_id, chunk_id FROM chunk_versions WHERE corpus_version=%s AND doc_id LIKE 'CRT-CARD-%%' ORDER BY chunk_id LIMIT 1", (CV,)).fetchone()
    app = coding_app()
    sid = session(conn, app)
    t = tech(3, "main", 82, ev=[chunk(conn, 3)])
    t["eval"] = {**t["eval"], "card_ids": [doc]}
    ST.save_turn(conn, sid, CV, t)
    ST.save_turn(conn, sid, CV, t)                                           # 다시 저장해도 한 행
    assert conn.execute("SELECT chunk_id FROM interview_evidence WHERE session_id=%s AND role='card'", (sid,)).fetchall() == [(cid,)]
    assert conn.execute("SELECT card_ids FROM interview_turn WHERE session_id=%s", (sid,)).fetchone()[0] == [doc]      # 문항 칸에는 문서 id 그대로
