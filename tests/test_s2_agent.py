"""S2 면접관 에이전트(AGENT_LEAD_S2) 그래프: 실제 DB·PostgresSaver·가짜 LLM(규칙판 디스패처) + 대본대로 움직이는 가짜 면접관(FakeToolChat). S0_TEST_URL 필요.
확인하는 것: 10문항이 규칙판과 같은 행 모양으로 저장 · 도구 거절이 세어지고 실행되지 않음 · 예산/호출 실패/도구 미호출 → 규칙판 대체 처리 ·
재개(interrupt는 도구 안) · 다른 phase 재개 값 무시 · tier 1·2 원문이 에이전트에게 안 감 · 플래그가 꺼지면 규칙판 그래프 그대로."""
import copy
import json
import re

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from interview_app.config import Settings, load_settings
from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.llm.tool_chat import FakeToolChat
from interview_app.s0.decide import save_decision
from interview_app.s0.invite import issue_invite, start_with_token
from interview_app.s0.schemas import HrDecision
from interview_app.s2.graph import GraphVersionMismatch, build_s2_graph, resume, run_config, start
from interview_app.s2.llm import LabRouter
from conftest import needs_db
from test_s2_graph import ANS, Fake, event, turns, waiting

pytestmark = needs_db
S = load_settings()
KINDS = ["main", "f1", "f2", "main", "f1", "f2", "main", "f1"]


class Policy:
    """대본: 표준 8개 기술 문항(main·f1·f2 …)을 write → ask → score 순서로 진행한다. pre=처음에 던질 (이름, 인자) 목록(거절 시험용).
    mute=처음 몇 번은 도구 없이 글만 냄. down=예외를 던질 호출 번호 집합."""

    def __init__(self, pre=(), mute=0, down=(), kinds=KINDS):
        self.pre, self.mute, self.down, self.kinds = list(pre), mute, set(down), kinds
        self.n = self.ti = self.calls = 0
        self.phase = "write"
        self.qid = None
        self.topics = None
        self.rejects_seen = []

    def call(self, name, **args):
        self.calls_made = getattr(self, "calls_made", 0) + 1
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{self.calls_made}", "type": "tool_call"}])

    def __call__(self, messages):
        self.calls += 1
        if self.calls in self.down:
            raise LLMError("시험용 호출 실패")
        if self.topics is None:
            ctx = next(m.content for m in messages if isinstance(m, HumanMessage))
            self.topics = re.search(r"## 주제 후보[^\n]*\n([^\n]+)", ctx).group(1).split(", ")
        last = messages[-1]
        if self.mute > 0:
            self.mute -= 1
            return AIMessage(content="도구 없이 글만 씁니다")
        if isinstance(last, ToolMessage):
            r = json.loads(last.content)
            if r.get("ok") is False:
                self.rejects_seen.append(r["rejected"])
            elif self.phase == "write" and "question_id" in r:
                self.qid, self.phase = r["question_id"], "ask"
            elif self.phase == "ask":
                self.phase = "score"
            elif self.phase == "score":
                self.phase, self.n = "write", self.n + 1
        if self.pre:
            name, args = self.pre.pop(0)
            return self.call(name, **args)
        if self.phase == "write" and not (isinstance(last, ToolMessage) and "question_id" in json.loads(last.content)):
            if self.n >= len(self.kinds):
                return self.call("end_interview", reason="문항을 모두 채움")
            kind = self.kinds[self.n]
            if kind == "main":
                topic = self.topics[self.ti % len(self.topics)]
                self.ti += 1
                return self.call("write_question", kind="main", topic=topic)
            return self.call("write_question", kind=kind, focus="직전 답변의 핵심")
        if self.phase == "ask":
            return self.call("ask_candidate", question_id=self.qid)
        return self.call("score_answer", question_id=self.qid)


def make_agent_graph(url, saver, fake, policy, settings=S):
    ext = FakeProvider(fake, name="anthropic", model="fake-ext", is_onprem=False)
    on = FakeProvider(fake, name="ollama", model="fake-on", is_onprem=True)
    router = LabRouter(settings, LLMRouter(settings, external=ext, onprem=on), consent_api=True)
    llm = FakeToolChat(script=policy)
    g, D = build_s2_graph(settings, connect=lambda: connect(url), router=router, checkpointer=saver, agent_llm=llm)
    return g, D, router, llm


@pytest.fixture
def agent_on(monkeypatch):
    monkeypatch.setenv("AGENT_LEAD_S2", "1")


@pytest.fixture
def interview_app(conn, new_app):
    def make(handoff=True, base="T01_kim", posting=None):
        app = new_app(base, posting=posting)
        assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
        conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        start_with_token(conn, issue_invite(conn, app, "담당관A"), str(app), "t")
        if handoff:
            conn.execute("""INSERT INTO handoff (application_id, check_in_list, weak_value, weak_basis, coverage) VALUES
                            (%s,%s,'COL','no_citation','{}')""", (app, json.dumps([{"kind": "check_in", "text": "프로젝트에서 본인 역할을 확인"}])))
        return app
    return make


def run(url, app, texts, policy, fake=None, settings=S):
    fake = fake or Fake(totals=(80,))
    with open_checkpointer(url) as saver:
        g, D, router, llm = make_agent_graph(url, saver, fake, policy, settings)
        start(g, settings, D, app)
        out = None
        for t in texts:
            out = resume(g, settings, app, event(t) if isinstance(t, str) else t)
        return g, D, llm, out


def result_agent(conn, app):
    return conn.execute("""SELECT report FROM interview_result r JOIN interview_session s USING (session_id) WHERE s.application_id=%s""", (app,)).fetchone()


def test_agent_runs_ten_items_with_the_same_row_shape_as_the_rule_version(agent_on, s0_db_url, conn, interview_app):
    app = interview_app()
    pol = Policy()
    g, D, llm, out = run(s0_db_url, app, [ANS] * 10, pol)
    rows = turns(conn, app)
    assert [r[1] for r in rows] == ["q1", "q2"] + KINDS and len(rows) == 10                  # 규칙판과 같은 10문항 모양
    assert all(r[3] is None for r in rows[:2]) and all(r[3] in ("상", "중", "하") for r in rows[2:])
    assert all(r[5] <= S.get("interview.question_max_chars") for r in rows)                  # 110자: 방어는 도구 안에서 그대로
    res = conn.execute("""SELECT tech_score, provisional FROM interview_result r JOIN interview_session s USING (session_id)
                          WHERE s.application_id=%s""", (app,)).fetchone()
    assert 0 < res[0] <= 100 and res[1] is False and out["final"]["tech_score"] == float(res[0])   # 점수는 코드가 계산
    ag = out["final"]["agent"]
    assert ag["rejects_count"] == 0 and ag["fallbacks_count"] == 0 and len(ag["decisions"]) == 8
    assert ag["tool_calls"] == 24 and ag["llm_calls"] == 24                                   # 문항마다 write·ask·score 3번
    assert out["final"]["graph_version"] == S.get("interview.agent.graph_version")
    assert conn.execute("SELECT count(*) FROM v_interview_confidential_external").fetchone()[0] == 0   # RAG-17
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "coding"   # 상태는 이 그래프가 안 바꿈
    n_agent = conn.execute("""SELECT count(*) FROM interview_llm_call c JOIN interview_session s USING (session_id)
                              WHERE s.application_id=%s AND c.purpose LIKE 'agent:%%'""", (app,)).fetchone()[0]
    assert n_agent == ag["llm_calls"] > 0                                                      # 에이전트 호출도 감사 표에 남음
    meta = conn.execute("""SELECT meta->'agent' FROM interview_turn t JOIN interview_session s USING (session_id)
                           WHERE s.application_id=%s AND t.item=3""", (app,)).fetchone()[0]
    assert meta["kind"] == "main" and meta["difficulty"] in ("상", "중", "하")               # 에이전트가 고른 것이 문항 meta에 남음


def test_agent_tool_rejections_are_counted_and_not_executed(agent_on, s0_db_url, conn, interview_app):
    app = interview_app()
    pol = Policy(pre=[("end_interview", {"reason": "일찍 끝내기"}), ("write_question", {"kind": "f2"}),
                      ("write_question", {"kind": "main", "topic": "없는주제"}), ("ask_candidate", {"question_id": "q9"})])
    g, D, llm, out = run(s0_db_url, app, [ANS] * 10, pol)
    ag = out["final"]["agent"]
    assert [x["tool"] for x in ag["rejects"]] == ["end_interview", "write_question", "write_question", "ask_candidate"]
    assert "아직 2문항" in ag["rejects"][0]["reason"] and "이어갈 주제가 없습니다" in ag["rejects"][1]["reason"]
    assert len(pol.rejects_seen) == 4                                                          # 거절 사유가 에이전트에게 돌아감
    assert len(turns(conn, app)) == 10                                                         # 거절된 시도는 행을 만들지 않음


def test_text_only_agent_falls_back_to_the_rule_version_for_that_question(agent_on, s0_db_url, conn, interview_app):
    app = interview_app()
    pol = Policy(mute=3)                                                                       # nudge_max(2) 초과 → 3번 문항은 규칙판이 대신 처리
    g, D, llm, out = run(s0_db_url, app, [ANS] * 10, pol)
    ag = out["final"]["agent"]
    assert ag["fallbacks_count"] == 1 and ag["fallbacks"][0]["why"] == "도구를 호출하지 않음" and ag["fallbacks"][0]["after_item"] == 2
    rows = turns(conn, app)
    assert len(rows) == 10 and rows[2][1] == "main"
    metas = [r[0] for r in conn.execute("""SELECT meta->'agent' FROM interview_turn t JOIN interview_session s USING (session_id)
                                           WHERE s.application_id=%s ORDER BY t.item""", (app,)).fetchall()]
    assert metas[2] is None and metas[3] is not None                                           # 대신 처리한 문항에는 에이전트 기록이 없고, 다음 문항부터 에이전트


def test_agent_llm_down_runs_the_whole_interview_like_the_rule_version(agent_on, s0_db_url, conn, interview_app):
    app = interview_app()
    pol = Policy(down=set(range(1, 200)))                                                      # 에이전트 호출이 모두 실패
    g, D, llm, out = run(s0_db_url, app, [ANS] * 10, pol)
    ag = out["final"]["agent"]
    assert len(turns(conn, app)) == 10 and ag["fallbacks_count"] == 8 and ag["errors"] and ag["decisions"] == []
    assert out["final"]["score"]["provisional"] is False


def test_agent_auth_error_stops(agent_on, s0_db_url, interview_app):
    app = interview_app()

    def denied(messages):
        raise AuthError("401")
    with open_checkpointer(s0_db_url) as saver:
        g, D, router, llm = make_agent_graph(s0_db_url, saver, Fake(), denied)
        start(g, S, D, app)
        resume(g, S, app, event())                                                             # q1
        with pytest.raises(AuthError):
            resume(g, S, app, event())                                                         # q2 뒤 에이전트 첫 호출


def test_agent_waits_inside_the_tool_and_ignores_wrong_phase_events(agent_on, s0_db_url, conn, interview_app):
    app = interview_app()
    with open_checkpointer(s0_db_url) as saver:
        g, D, router, llm = make_agent_graph(s0_db_url, saver, Fake(), Policy())
        start(g, S, D, app)
        resume(g, S, app, event())
        resume(g, S, app, event())                                                             # q2 → 에이전트가 3번을 만들고 ask_candidate에서 대기
        assert waiting(g, app) == ("tools",)                                                   # interrupt는 도구 안
        q = g.get_state(run_config(S, app)).tasks[0].interrupts[0].value
        resume(g, S, app, event(phase="S1"))                                                   # 다른 단계 사건 → 무시, 같은 질문에서 다시 대기
        resume(g, S, app, {"nonsense": 1})
        assert waiting(g, app) == ("tools",)
        assert g.get_state(run_config(S, app)).tasks[0].interrupts[0].value["question"] == q["question"]
        assert len(turns(conn, app)) == 2                                                      # 아직 저장 안 됨(부작용 없음)
        out = resume(g, S, app, event())
        flags = g.get_state(run_config(S, app)).values["event_flags"]
        assert sum(1 for f in flags if "ignored_event" in f) == 2
        assert len(turns(conn, app)) == 3 and waiting(g, app) == ("tools",)                  # 3번 저장 → 다음 질문 대기


def test_agent_resumes_from_a_new_process_connection(agent_on, s0_db_url, conn, interview_app):
    app = interview_app()
    pol = Policy()
    with open_checkpointer(s0_db_url) as saver:                                                # 연결을 닫았다 다시 열어도 같은 thread로 이어짐
        g, D, router, llm = make_agent_graph(s0_db_url, saver, Fake(), pol)
        start(g, S, D, app)
        for _ in range(3):
            resume(g, S, app, event())
    pol2 = Policy(kinds=KINDS[1:])                                                             # 새 면접관: 3번(main)은 이미 했으니 f1부터
    pol2.n, pol2.phase = 0, "write"
    with open_checkpointer(s0_db_url) as saver:
        g, D, router, llm = make_agent_graph(s0_db_url, saver, Fake(), pol2)
        assert waiting(g, app) == ("tools",)
        # 도구가 다시 돌면 같은 질문(question_id)에 대해 interrupt가 재개 값을 받는다
        out = resume(g, S, app, event())
    assert len(turns(conn, app)) >= 4


def test_nothing_from_tier_1_or_2_reaches_the_agent(agent_on, s0_db_url, conn, interview_app):
    app = interview_app()
    pol = Policy()
    g, D, llm, out = run(s0_db_url, app, [ANS] * 10, pol)
    seen = "\n".join(llm.seen)
    rows = conn.execute("""SELECT e.chunk_id, t.min_tier FROM interview_evidence e JOIN interview_turn t USING (session_id, item)
                           JOIN interview_session s USING (session_id) WHERE s.application_id=%s AND e.role='question'""", (app,)).fetchall()
    low = {cid for cid, tier in rows if tier in (1, 2)}
    assert low, "이 시나리오에는 tier 1·2 근거 꼬리가 있어야 한다"
    for cid in low:
        c = D.by_id[cid]
        assert c["text"][:40] not in seen and c["title"] not in seen                          # 원문·제목이 에이전트 맥락에 없음
        assert all(w not in seen for w in c["forbid"] if len(w) >= 2)                         # 금지 낱말도 없음
    assert all(cid not in seen for cid in low)                                                 # tier 1·2 문서 ID도 돌려주지 않음(질문에서만 씀)


def test_flag_off_keeps_the_rule_graph_and_version(monkeypatch, s0_db_url):
    monkeypatch.delenv("AGENT_LEAD_S2", raising=False)
    with open_checkpointer(s0_db_url) as saver:
        g, D, router, llm = make_agent_graph(s0_db_url, saver, Fake(), Policy())
    names = set(g.get_graph().nodes)
    assert "tools" not in names and "interviewer" not in names and {"generate", "ask", "evaluate", "save", "decide"} <= names
    from interview_app.s2 import agent_rules
    assert agent_rules.graph_version(S) == S.get("interview.graph_version")


def test_graph_version_mismatch_between_agent_and_rule_runs_is_refused(monkeypatch, s0_db_url, interview_app):
    app = interview_app()
    monkeypatch.setenv("AGENT_LEAD_S2", "1")
    with open_checkpointer(s0_db_url) as saver:
        g, D, router, llm = make_agent_graph(s0_db_url, saver, Fake(), Policy())
        start(g, S, D, app)
    monkeypatch.delenv("AGENT_LEAD_S2")                                                        # 규칙판으로 재개하려 하면 막힘
    with open_checkpointer(s0_db_url) as saver:
        g2, D2, _, _ = make_agent_graph(s0_db_url, saver, Fake(), Policy())
        with pytest.raises(GraphVersionMismatch):
            resume(g2, S, app, event())
