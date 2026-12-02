"""S2 화상 면접 그래프: 실제 DB·PostgresSaver·가짜 LLM(내용에 따라 답하는 디스패처). S0_TEST_URL 필요.
검색은 임베딩 없이(대체 순위), 답변 관련도(CE)·NLI 모델은 없이 돈다 — 모델 연동은 실제 구성 점검에서 따로 본다."""
import json

import pytest

from interview_app.config import load_settings
from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.llm.providers import AuthError, FakeProvider
from interview_app.llm.router import LLMRouter
from interview_app.s0.decide import save_decision
from interview_app.s0.invite import issue_invite, start_with_token
from interview_app.s0.schemas import HrDecision
from interview_app.s2.graph import GraphVersionMismatch, build_s2_graph, resume, run_config, start
from interview_app.s2.llm import LabRouter
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
ANS = "주문 요청마다 멱등 키를 만들어 같은 키의 요청은 한 번만 처리하도록 하고, 처리 결과를 저장해 재시도에 같은 응답을 돌려주도록 구현했습니다."


def event(text=ANS, kind="answer", phase="S2"):
    return {"phase": phase, "kind": kind, "text": text}


class Fake:
    """프롬프트 내용에 따라 답하는 가짜 LLM. totals = 기술 문항 평가 점수 순서(소진하면 마지막 값 반복)."""

    def __init__(self, totals=(80,), eval_garbage=0, scores_garbage=0, long_question=False, shorten_fails=False):
        self.totals, self.i = list(totals), 0
        self.eval_garbage, self.scores_garbage = eval_garbage, scores_garbage
        self.long, self.shorten_fails = long_question, shorten_fails
        self.calls = []

    def next_total(self):
        t = self.totals[min(self.i, len(self.totals) - 1)]
        self.i += 1
        return t

    def scores(self, total):
        a, b, c = round(total * 0.3), round(total * 0.3), round(total * 0.25)
        d = total - a - b - c                                   # 합이 정확히 total
        return {"accuracy": a, "applicability": b, "depth": c, "evidence": d}

    def __call__(self, prompt: str) -> str:
        self.calls.append(prompt)
        if "점수만 매기세요" in prompt:
            if self.scores_garbage:
                self.scores_garbage -= 1
                return "형식이 아님"
            return json.dumps({"scores": self.scores(self.next_total())})
        if "기술 면접 평가관" in prompt:
            if self.eval_garbage:
                self.eval_garbage -= 1
                return "형식이 아님"
            total = self.next_total()
            return json.dumps({"strengths": [{"axis": "이해", "point": "질문의 핵심을 잡았습니다", "quote": ANS[:30]}], "weaknesses": [],
                               "comment": "근거가 있습니다", "card_signal_met": False, "card_signal_reason": "", "card_signal_quote": "",
                               "scores": self.scores(total)})
        if "면접 위원장" in prompt:
            return json.dumps({"recommendation": "추가 면접 필요", "reason": "확인할 점이 남았습니다", "tech_summary": "기술 요약",
                               "culture_summary": "조직 요약", "next_interview_focus": "역할 확인", "strengths": [], "concerns": []})
        if "기술 면접 답변을 분석" in prompt:
            return json.dumps({"analysis_summary": "멱등 키로 중복 요청을 막았다", "concepts": ["멱등성"]})
        if "새 주제의 첫 기술 질문" in prompt:
            q = ("주문 요청이 반복해서 들어오는 상황에서 어떤 방식으로 중복 처리를 막으셨고 그 선택의 이유와 한계는 무엇이라고 보시는지 구체적인 경험을 근거로 자세히 설명해 주시겠어요? "
                 "측정한 결과도 함께 말씀해 주세요 추가로 운영 중 장애가 났을 때 어떻게 대응했는지도 말씀해 주세요") if self.long else \
                "주문 요청이 반복될 때 중복 처리를 어떻게 막으셨는지 말씀해 주시겠어요?"
            return json.dumps({"question": q, "situation": "공연 예매 오픈 순간 같은 요청이 여러 번 들어옵니다", "jdc_id": "", "used_exp_ids": []})
        if "재질문을 하나 만드세요" in prompt:
            return json.dumps({"question": "방금 질문의 핵심만 좁혀서, 중복을 막는 첫 단계가 무엇인지 말씀해 주시겠어요?", "used_doc_ids": [], "aim": "확인"})
        if "지원자가 이 주제에" in prompt:
            return json.dumps({"question": "그 방식이 실패하는 경우는 어떤 상황이라고 보시나요?", "based_on": "멱등 키를 만들어", "premise": "지원자는 멱등 키를 만들었다"})
        if "이 문항은 점수를 매" in prompt:
            return json.dumps({"opinion": "경험을 구체적으로 말했습니다", "evidence_quotes": [ANS[:20]], "consistency": "일치", "follow_check": "역할 확인"})
        if "1번 문항입니다" in prompt:
            return json.dumps({"question": "이력서에 적으신 주문 중복 방지 경험에서 본인이 직접 한 일을 말씀해 주시겠어요?", "target_exp_id": "project#1", "claim": "중복 방지"})
        if "2번 문항입니다" in prompt:
            return json.dumps({"question": "함께 일하던 사람과 방식이 달라 일이 멈췄던 경험을 말씀해 주시겠어요?"})
        if "면접 질문이 너무 깁니다" in prompt:
            if self.shorten_fails:
                return json.dumps({"question": "여전히 아주 긴 질문입니다 " * 12})
            return json.dumps({"question": "중복 처리를 어떻게 막으셨는지 말씀해 주시겠어요?"})
        if "면접 질문을 고쳐 주세요" in prompt or "방금 만든 꼬리 질문" in prompt:
            return json.dumps({"question": "그 방식이 실패하는 경우는 어떤 상황인가요?", "based_on": "멱등 키를 만들어", "premise": "x"})
        return "{}"


def make_graph(url, saver, fake):
    ext = FakeProvider(fake, name="anthropic", model="fake-ext", is_onprem=False)
    on = FakeProvider(fake, name="ollama", model="fake-on", is_onprem=True)
    router = LabRouter(S, LLMRouter(S, external=ext, onprem=on), consent_api=True)
    return build_s2_graph(S, connect=lambda: connect(url), router=router, checkpointer=saver) + (router,)


@pytest.fixture
def interview_app(conn, new_app):
    def make(handoff=True, base="T01_kim", posting=None):
        app = new_app(base, posting=posting)
        assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
        conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        start_with_token(conn, issue_invite(conn, app, "담당관A"), str(app), "t")            # status = coding
        if handoff:
            conn.execute("""INSERT INTO handoff (application_id, check_in_list, weak_value, weak_basis, coverage) VALUES
                            (%s,%s,'COL','no_citation','{}')""", (app, json.dumps([{"kind": "check_in", "text": "프로젝트에서 본인 역할을 확인"}])))
        return app
    return make


def waiting(g, app):
    return g.get_state(run_config(S, app)).next


def drive(g, app, texts):
    out = None
    for t in texts:
        out = resume(g, S, app, event(t) if isinstance(t, str) else t)
    return out


def turns(conn, app):
    return conn.execute("""SELECT t.item, t.kind, t.track, t.band, t.min_tier, length(t.question), e.total, t.supp_of, t.retry_of
                           FROM interview_turn t JOIN interview_session s USING (session_id) LEFT JOIN interview_eval e USING (session_id, item)
                           WHERE s.application_id=%s ORDER BY t.item""", (app,)).fetchall()


def test_full_interview_runs_ten_items_and_saves_everything(s0_db_url, conn, interview_app):
    app = interview_app()
    fake = Fake(totals=(80,))
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, fake)
        start(g, S, D, app)
        assert waiting(g, app) == ("ask",)
        out = drive(g, app, [ANS] * 10)
        assert waiting(g, app) == ()
    rows = turns(conn, app)
    kinds = [r[1] for r in rows]
    assert len(rows) == 10 and kinds[:2] == ["q1", "q2"] and kinds[2:] == ["main", "f1", "f2", "main", "f1", "f2", "main", "f1"]
    assert all(r[3] is None for r in rows[:2]) and all(r[3] in ("상", "중", "하") for r in rows[2:])
    assert all(r[5] <= S.get("interview.question_max_chars") for r in rows)                    # 110자
    res = conn.execute("""SELECT tech_score, provisional, recommendation, ref_sum FROM interview_result r JOIN interview_session s USING (session_id)
                          WHERE s.application_id=%s""", (app,)).fetchone()
    assert 0 < res[0] <= 100 and res[1] is False and res[2] == "extra_interview" and float(res[3]) == 10.1
    assert out["final"]["tech_score"] == float(res[0])
    st = conn.execute("SELECT status, q1_source FROM interview_session WHERE application_id=%s", (app,)).fetchone()
    assert st == ("done", "handoff")                                                           # 1번은 handoff 목록에서
    assert conn.execute("SELECT count(*) FROM interview_llm_call c JOIN interview_session s USING (session_id) WHERE s.application_id=%s",
                        (app,)).fetchone()[0] > 10
    assert conn.execute("SELECT count(*) FROM v_interview_confidential_external").fetchone()[0] == 0   # RAG-17: 기밀 호출이 외부로 간 건 0
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "coding"   # 상태는 이 그래프가 안 바꿈


def test_tail_questions_use_onprem_and_main_questions_may_use_external(s0_db_url, conn, interview_app):
    app = interview_app()
    fake = Fake(totals=(80,))
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, fake)
        start(g, S, D, app)
        drive(g, app, [ANS] * 5)                                                               # q1·q2·main·f1·f2
    rows = turns(conn, app)
    by_kind = {r[1]: r[4] for r in rows}
    assert by_kind["f1"] <= 2 and by_kind["f2"] == 1 and by_kind["main"] == 3 and by_kind["q1"] == 3
    calls = conn.execute("""SELECT purpose, provider, min_tier FROM interview_llm_call c JOIN interview_session s USING (session_id)
                            WHERE s.application_id=%s""", (app,)).fetchall()
    assert all(p == "ollama" for purpose, p, tier in calls if tier in (1, 2))                  # tier 1·2 호출은 온프레미스만


def test_wrong_phase_and_bad_shape_events_are_ignored_and_the_same_question_waits(s0_db_url, interview_app):
    app = interview_app()
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, Fake())
        start(g, S, D, app)
        before = g.get_state(run_config(S, app)).tasks[0].interrupts[0].value["question"]
        out = resume(g, S, app, event(phase="S3"))
        assert waiting(g, app) == ("ask",) and any("ignored_event" in f for f in out["event_flags"])
        resume(g, S, app, {"phase": "S2", "kind": "dance"})
        resume(g, S, app, {"text": "phase 없음"})
        assert g.get_state(run_config(S, app)).tasks[0].interrupts[0].value["question"] == before
        assert len(g.get_state(run_config(S, app)).values.get("turns", [])) == 0


def test_candidate_quit_ends_with_a_partial_result(s0_db_url, conn, interview_app):
    app = interview_app()
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, Fake())
        start(g, S, D, app)
        drive(g, app, [ANS, ANS, event(kind="quit")])
        assert waiting(g, app) == ()
    st = conn.execute("SELECT status FROM interview_session WHERE application_id=%s", (app,)).fetchone()[0]
    assert st == "quit" and len(turns(conn, app)) == 2                                        # 중단한 문항은 저장하지 않음
    assert conn.execute("SELECT count(*) FROM interview_result r JOIN interview_session s USING (session_id) WHERE s.application_id=%s",
                        (app,)).fetchone()[0] == 1


def test_silent_answer_scores_zero_and_moves_on_without_a_supplementary_question(s0_db_url, conn, interview_app):
    app = interview_app()
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, Fake())
        start(g, S, D, app)
        drive(g, app, [ANS, ANS, event(kind="silent")])
        out = g.get_state(run_config(S, app)).values
    t = [r for r in turns(conn, app) if r[0] == 3][0]
    assert t[6] == 0 and not any(x["kind"] == "supp" for x in out["turns"])
    assert out["turns"][2]["status_db"] == "silent"


def test_low_main_score_asks_a_retry_at_a_lower_band(s0_db_url, conn, interview_app):
    app = interview_app()
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, Fake(totals=(10, 70)))
        start(g, S, D, app)
        drive(g, app, [ANS, ANS, ANS, ANS])                                                     # q1 q2 main(10) retry
    rows = turns(conn, app)
    assert [r[1] for r in rows] == ["q1", "q2", "main", "retry"] and rows[3][8] == 3            # retry_of = 3번 문항
    assert (rows[2][3], rows[3][3]) == ("중", "하")                                              # 상·중이면 한 단계 내려 다시 묻는다


def test_failed_evaluation_is_rescored_with_scores_only_prompt(s0_db_url, conn, interview_app):
    app = interview_app()
    fake = Fake(totals=(75,), eval_garbage=2)                                                   # 평가 JSON 2번 모두 실패 → 점수 4칸 재평가
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, fake)
        start(g, S, D, app)
        drive(g, app, [ANS, ANS, ANS])
        vals = g.get_state(run_config(S, app)).values
    ev = vals["turns"][2]["eval"]
    assert ev["total"] == 75 and ev["rescored"] and not ev["parse_error"]
    assert any("점수만 매기세요" in c for c in fake.calls)


def test_double_evaluation_failure_asks_a_supplementary_question_not_counted_in_ten(s0_db_url, conn, interview_app):
    app = interview_app()
    fake = Fake(totals=(70,), eval_garbage=2, scores_garbage=2)                                  # 평가·재평가 모두 실패
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, fake)
        start(g, S, D, app)
        drive(g, app, [ANS, ANS, ANS])
        q = g.get_state(run_config(S, app)).tasks[0].interrupts[0].value
        assert q["kind"] == "supp" and "구체적으로" in q["question"]                              # 코드 틀 질문(원래 문항 답변 인용)
        assert q["item"] == 3                                                                    # 10문항에 세지 않음 → 문항 번호는 그대로
        drive(g, app, [ANS])                                                                     # 보충 답변 → 처음 답 + 보충 답으로 평가
        vals = g.get_state(run_config(S, app)).values
    rows = turns(conn, app)
    assert [r[1] for r in rows][2:4] == ["main", "supp"] and rows[3][7] == 3                    # supp_of = 3
    assert vals["turns"][3]["eval"]["total"] == 70
    assert vals["next_kind"] in ("f1", "f2", "main")                                             # 분기는 원래 문항처럼 이어감


def test_supplementary_failure_leaves_the_item_unmeasured_and_the_result_provisional(s0_db_url, conn, interview_app):
    app = interview_app()
    fake = Fake(totals=(70,), eval_garbage=4, scores_garbage=4)                                  # 원래 + 보충 모두 평가 실패
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, fake)
        start(g, S, D, app)
        drive(g, app, [ANS, ANS, ANS, ANS, event(kind="quit")])
    res = conn.execute("""SELECT provisional, provisional_reason FROM interview_result r JOIN interview_session s USING (session_id)
                          WHERE s.application_id=%s""", (app,)).fetchone()
    assert res[0] is True and "3번" in res[1]


def test_questions_are_forced_under_the_length_limit(s0_db_url, conn, interview_app):
    app = interview_app()
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, Fake(long_question=True, shorten_fails=True))
        start(g, S, D, app)
        drive(g, app, [ANS, ANS])
        q = g.get_state(run_config(S, app)).tasks[0].interrupts[0].value["question"]
    assert len(q) <= S.get("interview.question_max_chars")                                        # 줄이기가 계속 실패해도 끝까지 지킴 (1109r)


def test_no_handoff_falls_back_to_resume_and_default_second_question(s0_db_url, conn, interview_app):
    app = interview_app(handoff=False)
    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, Fake())
        start(g, S, D, app)
        drive(g, app, [ANS, ANS])
        vals = g.get_state(run_config(S, app)).values
    assert vals["q1_source"] == "resume"
    q2 = vals["turns"][1]
    assert q2["fallback"] is True and "결핍 가치 없음" in q2["meta"]["deficit"]
    assert conn.execute("SELECT q1_source FROM interview_session WHERE application_id=%s", (app,)).fetchone()[0] == "resume"


def test_auth_error_stops(s0_db_url, interview_app):
    app = interview_app()

    def denied(prompt):
        raise AuthError("401")

    with open_checkpointer(s0_db_url) as saver:
        with pytest.raises(AuthError):
            g, D, router = make_graph(s0_db_url, saver, denied)
            start(g, S, D, app)


def test_graph_version_is_checked_on_resume(s0_db_url, interview_app):
    app = interview_app()

    class Other:
        def get(self, k):
            return "other" if k == "interview.graph_version" else S.get(k)

    with open_checkpointer(s0_db_url) as saver:
        g, D, router = make_graph(s0_db_url, saver, Fake())
        start(g, S, D, app)
        with pytest.raises(GraphVersionMismatch):
            resume(g, Other(), app, event())
