"""S1 출제 에이전트(AGENT_LEAD_S1) 그래프: 실제 DB·PostgresSaver·실제 샌드박스 검증·가짜 LLM + 대본대로 움직이는 가짜 출제 에이전트(FakeToolChat). S0_TEST_URL 필요.
확인하는 것: 같은 행 모양(coding_problem·coding_attempt·coding_result) · 도구 거절이 세어지고 실행되지 않음 · 검증 없이 3번 배정 불가 ·
수정 1회·대체 문제 · 시간 상한·호출 실패·도구 미호출 → 규칙판 경로 · 에이전트가 지원자 코드·문서 본문·출제 원문을 안 봄 · 플래그 꺼지면 규칙판 그래프 그대로."""
import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.llm.providers import AuthError, LLMError
from interview_app.llm.tool_chat import FakeToolChat
from interview_app.s1 import exam
from interview_app.s1.graph import GraphVersionMismatch, build_s1_graph, resume, run_config, start
from conftest import needs_db
from test_s1_graph import CT2, CT3, SOLUTION, SPEC, S, make_llm, pool, reply_for, took_exam, waiting  # noqa: F401  (pool·took_exam은 fixture)

pytestmark = needs_db


@pytest.fixture(autouse=True)
def flag_on(monkeypatch):
    monkeypatch.setenv("AGENT_LEAD_S1", "1")


class Pol:
    """대본: 제너레이터가 (도구 이름, 인자)를 내고 직전 도구 결과(dict)를 돌려받는다. 끝나면 글만 낸다."""

    def __init__(self, gen_fn, down=()):
        self.gen_fn, self.gen, self.n, self.down, self.rejected, self.last = gen_fn, None, 0, set(down), [], None

    def __call__(self, messages):
        self.n += 1
        if self.n in self.down:
            raise LLMError("시험용 호출 실패")
        last = messages[-1]
        r = json.loads(last.content) if isinstance(last, ToolMessage) else None
        if r is not None and r.get("ok") is False and "rejected" in r:
            self.rejected.append(r["rejected"])
        try:
            if self.gen is None:
                self.gen = self.gen_fn(self)
                step = next(self.gen)
            else:
                step = self.gen.send(r)
        except StopIteration:
            return AIMessage(content="끝")
        return AIMessage(content="", tool_calls=[{"name": step[0], "args": step[1], "id": f"c{self.n}", "type": "tool_call"}])


def happy(p):
    r = yield ("review_code", {})
    r = yield ("make_hyde", {})
    r = yield ("search_units", {"query": "이진 탐색 경계"})
    if r["critic_required"]:
        r = yield ("run_critic", {})
    r = yield ("write_problem", {})
    r = yield ("verify_problem", {"problem_id": r["problem_id"]})


def agent_for(pol, **kw):
    return FakeToolChat(script=pol, **kw)


def run(url, app, agent, *, settings=S, reply=None):
    llm, routers = make_llm(reply or reply_for())
    with open_checkpointer(url) as saver:
        g = build_s1_graph(settings, connect=lambda: connect(url), llm=llm, embedder=None, checkpointer=saver, agent_llm=agent)
        start(g, settings, app, "BE")
        assert waiting(g, app) == ("wait_ct2",)
        out = resume(g, settings, app, CT2)
        return waiting(g, app), out, routers


def test_agent_happy_path_same_rows_as_rule_version(s0_db_url, conn, took_exam):
    app = took_exam()
    pol = Pol(happy)
    nxt, out, _ = run(s0_db_url, app, agent_for(pol))
    assert nxt == ("S1.wait_ct_end",) and out["q3"] == {"source": "llm", "pid": f"llm-{app}"}
    assert out["level"] == "L5" and out["ag"]["rejects"] == [] and out["ag"]["fallbacks"] == []
    assert conn.execute("SELECT origin, status, grade, slot FROM coding_problem WHERE problem_id=%s", (f"llm-{app}",)).fetchone() == ("ai_live", "validated", "L5", 3)
    assert exam.attempt_of(conn, app, 3)["problem_id"] == f"llm-{app}"
    assert exam.submit(conn, S, app, 3, "python", SOLUTION)["pass"] == 100
    with open_checkpointer(s0_db_url) as saver:
        llm, _ = make_llm(reply_for())
        g2 = build_s1_graph(S, connect=lambda: connect(s0_db_url), llm=llm, embedder=None, checkpointer=saver, agent_llm=agent_for(Pol(happy)))
        out = resume(g2, S, app, CT3)
    r = conn.execute("""SELECT q3_grade, q3_scaled, s1_llm_calls, interview_band, fallback_flags, s1_trace FROM coding_result r
                        JOIN coding_session s USING (session_id) WHERE s.application_id=%s""", (app,)).fetchone()
    assert r[0] == "L5" and r[1] == 100 and r[3] == "상" and r[4] == [] and 0 < r[2] <= S.get("coding.s1_llm_limit")
    tr = r[5] if isinstance(r[5], dict) else json.loads(r[5])
    assert tr["agent"]["tool_calls"] >= 5 and tr["agent"]["rejects_count"] == 0           # 에이전트 기록은 기존 JSON 칸(s1_trace)에만
    assert conn.execute("SELECT count(*) FROM coding_review v JOIN coding_attempt a USING (attempt_id) JOIN coding_session s USING (session_id) "
                        "WHERE s.application_id=%s", (app,)).fetchone()[0] == 3


def test_rejected_attempts_are_counted_and_not_executed(s0_db_url, conn, took_exam):
    app = took_exam()

    def pol_fn(p):
        r = yield ("write_problem", {})                                  # 검색 전: 거절
        r = yield ("verify_problem", {"problem_id": f"llm-{app}"})        # 출제 전: 거절
        r = yield ("review_code", {})
        r = yield ("review_code", {})                                    # 두 번째: 거절
        r = yield ("search_units", {"query": "x"})
        ids = [x["doc_id"] for x in r["results"]]
        if not r["critic_required"]:
            r = yield ("run_critic", {})                                 # critic 불필요: 거절
            r = yield ("write_problem", {"doc_ids": ["NO-SUCH-DOC"]})    # 검색 결과에 없는 ID: 거절
        else:
            r = yield ("write_problem", {})                              # critic 없이: 거절
            r = yield ("run_critic", {})
        r = yield ("write_problem", {"doc_ids": ids if not r.get("rejected") and ids else None})
        pid = r["problem_id"]
        r = yield ("fix_problem", {"problem_id": pid})                    # 검증 전 수정: 거절
        r = yield ("write_problem", {})                                  # 두 번째 최초 출제: 거절
        assert conn.execute("SELECT count(*) FROM coding_attempt a JOIN coding_session s USING (session_id) WHERE s.application_id=%s AND a.slot=3",
                            (app,)).fetchone()[0] == 0                   # 검증 전에는 3번이 배정되지 않았다
        r = yield ("verify_problem", {"problem_id": pid})

    pol = Pol(pol_fn)
    g, out, _ = run(s0_db_url, app, agent_for(pol))
    assert out["q3"]["source"] == "llm"
    rej = out["ag"]["rejects"]
    assert len(rej) >= 5 and {x["tool"] for x in rej} >= {"write_problem", "verify_problem", "review_code", "fix_problem"}
    assert len(pol.rejected) == len(rej)                                  # 거절 사유는 에이전트에게 그대로 돌아갔다
    assert out["gen_attempts"] == 1                                       # 거절된 write_problem은 출제 호출을 하지 않음


def test_verify_failure_then_fix_then_pass(s0_db_url, conn, took_exam):
    app = took_exam()
    bad = dict(SPEC, wrongs=[SPEC["wrongs"][0]])                         # 오답 1개 → 첫 출제는 검증 실패
    state = {"n": 0}
    good_reply, bad_reply = reply_for(), reply_for(bad)

    def reply(prompt):                                                    # 출제 호출 첫 번째는 나쁜 설계, 두 번째(수정)는 정상
        if '"solution2"' in prompt:
            state["n"] += 1
            return (bad_reply if state["n"] == 1 else good_reply)(prompt)
        return good_reply(prompt)

    def pol_fn(p):
        r = yield ("review_code", {})
        r = yield ("search_units", {})
        if r["critic_required"]:
            r = yield ("run_critic", {})
        r = yield ("write_problem", {})
        pid = r["problem_id"]
        r = yield ("verify_problem", {"problem_id": pid})
        assert r["verified"] is False and r["error"]
        r = yield ("fix_problem", {"problem_id": pid, "reason": "오답 풀이를 더 다양하게"})
        r = yield ("verify_problem", {"problem_id": pid})

    g, out, _ = run(s0_db_url, app, agent_for(Pol(pol_fn)), reply=reply)
    assert out["q3"] == {"source": "llm", "pid": f"llm-{app}"} and out["gen_attempts"] == 2 and len(out["verify_errors"]) == 1


def test_two_failures_end_with_code_assigned_fallback(s0_db_url, conn, took_exam):
    app = took_exam()
    bad = dict(SPEC, wrongs=[SPEC["wrongs"][0]])

    def pol_fn(p):
        r = yield ("review_code", {})
        r = yield ("search_units", {})
        if r["critic_required"]:
            r = yield ("run_critic", {})
        r = yield ("write_problem", {})
        pid = r["problem_id"]
        r = yield ("verify_problem", {"problem_id": pid})
        r = yield ("fix_problem", {"problem_id": pid})
        r = yield ("verify_problem", {"problem_id": pid})                 # 두 번째 실패 → 코드가 대체 문제 배정

    g, out, _ = run(s0_db_url, app, agent_for(Pol(pol_fn)), reply=reply_for(bad))
    assert out["q3"] == {"source": "fallback", "pid": "q3-L5"} and "llm_verify_failed" in out["fallback_flags"]
    assert exam.attempt_of(conn, app, 3)["problem_id"] == "q3-L5"
    assert len(out["verify_errors"]) == 2


def test_agent_can_choose_fallback_and_cannot_skip_verification(s0_db_url, conn, took_exam):
    app = took_exam()

    def pol_fn(p):
        r = yield ("review_code", {})
        r = yield ("use_fallback", {"reason": "시간이 부족하다고 판단"})

    g, out, _ = run(s0_db_url, app, agent_for(Pol(pol_fn)))
    assert out["q3"] == {"source": "fallback", "pid": "q3-L5"} and exam.attempt_of(conn, app, 3)["problem_id"] == "q3-L5"
    assert out["level"] == "L5"                                            # 등급은 코드가 정한 그대로


def test_text_only_agent_falls_to_rule_path(s0_db_url, conn, took_exam):
    app = took_exam()
    g, out, _ = run(s0_db_url, app, agent_for(lambda m: AIMessage(content="글만 씁니다")))
    assert out["q3"]["source"] == "llm" and "agent_rule_path" in out["fallback_flags"]
    assert out["ag"]["fallbacks"][0]["why"] == "도구를 호출하지 않음" and out["ag"]["rule_steps"][:3] == ["review_12", "hyde", "retrieve"]
    assert exam.attempt_of(conn, app, 3)["problem_id"] == f"llm-{app}"


def test_agent_llm_down_still_finishes_by_rule_path(s0_db_url, conn, took_exam):
    app = took_exam()

    def down(m):
        raise LLMError("down")

    g, out, _ = run(s0_db_url, app, agent_for(down))
    assert out["q3"]["source"] == "llm" and "agent_rule_path" in out["fallback_flags"] and out["ag"]["errors"][0]["type"] == "LLMError"


def test_auth_error_stops(s0_db_url, took_exam):
    app = took_exam()

    def denied(m):
        raise AuthError("401")

    with pytest.raises(AuthError):
        run(s0_db_url, app, agent_for(denied))


def test_time_cap_hands_over_to_rule_path(s0_db_url, conn, took_exam):
    app = took_exam()

    class Slow:
        def get(self, k):
            return {**S.get(k), "wait_cap_s": 0} if k == "coding.agent" else S.get(k)

    def pol_fn(p):
        r = yield ("review_code", {})                                      # 상한 0초: 도구가 거절
        r = yield ("review_code", {})

    pol = Pol(pol_fn)
    g, out, _ = run(s0_db_url, app, agent_for(pol), settings=Slow())
    assert out["q3"]["source"] == "llm" and "agent_rule_path" in out["fallback_flags"]
    assert out["ag"]["fallbacks"][0]["why"].startswith("시간 상한")           # 첫 호출 전에 닿아 에이전트 호출 없이 규칙판 경로
    assert pol.n == 0


def test_tool_time_cap_rejects_with_reason(s0_db_url, conn, took_exam, monkeypatch):
    app = took_exam()
    import interview_app.s1.agent as AGM
    real = AGM.Agent.elapsed
    calls = {"n": 0}

    def elapsed(self, st):                                                  # 첫 도구까지는 0초, 그 뒤로는 상한 초과
        calls["n"] += 1
        return 0.0 if calls["n"] <= 3 else 10_000.0

    monkeypatch.setattr(AGM.Agent, "elapsed", elapsed)

    def pol_fn(p):
        r = yield ("review_code", {})
        r = yield ("search_units", {})

    pol = Pol(pol_fn)
    g, out, _ = run(s0_db_url, app, agent_for(pol))
    assert any("시간 상한" in x for x in pol.rejected) or out["ag"]["fallbacks"]
    assert out["q3"]["source"] in ("llm", "fallback") and "agent_rule_path" in out["fallback_flags"]


def test_agent_never_sees_candidate_code_docs_or_generated_problem(s0_db_url, conn, took_exam):
    app = took_exam()
    llm_ag = agent_for(Pol(happy))
    g, out, _ = run(s0_db_url, app, llm_ag)
    seen = "\n".join(llm_ag.seen)
    code1 = exam.slot_result(conn, app, 1)["code"].strip()
    assert code1[:40] not in seen and SOLUTION[:40] not in seen                            # 지원자 코드·정답 풀이 원문
    assert SPEC["statement"] not in seen and SPEC["generator"][:30] not in seen            # 출제 원문
    assert "이 지원자는 배열을 훑으며 누적하는" not in seen                                  # HyDE 원문
    from interview_app.s1 import retrieve as RT
    for did in out["retrieval"]["top"][:3]:
        p = RT.unit_payload(conn, did["id"])
        if p and p["text"]:
            assert p["text"][:60] not in seen and (not p["code"] or p["code"][:40] not in seen)   # 문서 본문·단위 코드


def test_flag_off_graph_is_the_rule_graph(s0_db_url, monkeypatch):
    monkeypatch.delenv("AGENT_LEAD_S1", raising=False)
    llm, _ = make_llm(reply_for())
    with open_checkpointer(s0_db_url) as saver:
        g = build_s1_graph(S, connect=lambda: connect(s0_db_url), llm=llm, embedder=None, checkpointer=saver, agent_llm=agent_for(Pol(happy)))
        nodes = set(g.get_graph().nodes)
    assert "tools" not in nodes and "interviewer" not in nodes and "S1.review_12" in nodes
    assert run_config(S, 1)["recursion_limit"] == S.get("coding.recursion_limit")


def test_graph_version_is_new_when_on_and_mismatch_refused(s0_db_url, took_exam, monkeypatch):
    app = took_exam()
    llm, _ = make_llm(reply_for())
    assert run_config(S, 1)["recursion_limit"] == S.get("coding.agent.recursion_limit")
    with open_checkpointer(s0_db_url) as saver:
        g = build_s1_graph(S, connect=lambda: connect(s0_db_url), llm=llm, embedder=None, checkpointer=saver, agent_llm=agent_for(Pol(happy)))
        start(g, S, app, "BE")                                                            # 에이전트판 graph_version으로 저장됨
        assert g.get_state(run_config(S, app)).values["graph_version"] == S.get("coding.agent.graph_version")
        monkeypatch.delenv("AGENT_LEAD_S1")
        with pytest.raises(GraphVersionMismatch):
            resume(g, S, app, CT2)                                                         # 규칙판이 에이전트판 스레드를 재개하면 거절
