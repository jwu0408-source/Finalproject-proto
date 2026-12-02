"""affect_agent — 표정 참고 수치를 글로 설명한다 (FR-04b, S3 TRD, DB 0031 `affect_note`·`interview_affect_run.agent_*`).

설계(10_architecture §6, 00_main_trd FR-04b, 90_open_items OPEN-C1 — 계정주 11-19 결정 (가): 테스트도 온프레미스)
- 면접 끝 일괄 작업에서 affect_compute(affect.finalize) 다음에 한 번 돈다. S3 judge 입력·점수·순위와 무관하고, 실패해도 면접 결과·S3 진행에는 영향이 없다.
- 온프레미스(ollama) 모델만 쓴다. 설정 llm.affect_agent_route 가 onprem 이 아니면 돌리지 않는다(DB CHECK: node='affect_agent' 는 provider='ollama' 만).
- ToolNode 루프. 읽기 전용 도구 4개(interview_traits · list_shift · pad_traits · get_affect). 도구 호출 ≤ affect.agent.max_tool_calls(2), LLM 호출 ≤ max_llm_calls(3),
  병렬 호출 허용(합산으로 센다), recursion_limit 명시. 상한은 프롬프트가 아니라 이 모듈의 카운터가 막는다.
- 도구는 숫자만 돌려준다(문항은 번호로만 가리킨다). 이력서·답변·질문 글은 도구에 없다.
- 검사(코드): 글 속 숫자는 도구가 돌려준 값이어야 하고, 금지 낱말(affect.banned_words)이 없어야 하며, 도구를 한 번은 읽어야 한다.
  통과하지 못하면 글을 저장하지 않고 수치만 남긴다(agent_status='numbers_only'). 감정 값은 점수·판정에 쓰지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from typing import Annotated, Any, Callable

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from typing_extensions import TypedDict

from interview_app.llm.providers import LLMError

PROMPT_VERSION = "affect_agent_v1"

SYSTEM = (
    "당신은 면접 영상에서 계산된 '표정 기반 참고 수치'를 설명하는 보조자입니다. 이 수치는 평가·점수·합격 판단에 쓰이지 않습니다.\n"
    "규칙:\n"
    "1. 먼저 도구로 수치를 읽습니다. 도구는 모두 읽기 전용이고 호출은 최대 {tools}번까지입니다.\n"
    "2. 글에 쓰는 숫자는 도구가 돌려준 값을 그대로 옮깁니다. 계산하거나 반올림하거나 새 숫자를 만들지 않습니다.\n"
    "3. 문항은 번호로만 가리킵니다(예: 4번 문항). 질문·답변 내용은 알지 못합니다.\n"
    "4. 수치의 크기와 문항 사이의 차이만 있는 그대로 서술합니다(예: '평균 61.2로 중간 수준', '5번 문항이 평소에서 벗어남'). "
    "그 수치가 어떤 감정·태도·성격·상태를 뜻하는지 풀이하는 말('의미합니다', '시사합니다', '반응이 나타났습니다' 등)은 쓰지 않습니다. "
    "상대의 마음·속내·진실성을 짐작하는 말, 나이·성별·인종에 관한 말, 점수·합격·순위에 관한 말도 쓰지 않습니다.\n"
    "5. 한국어 한 단락, 4~6문장으로 씁니다."
)
USER = "interview_traits와 list_shift를 모두 읽고, 이 면접의 표정 참고 수치를 한 단락으로 서술해 주세요. 평소에서 벗어난 문항이 없으면 없다고 씁니다."

_NUM = re.compile(r"(문항\s*)?(-?\d+(?:\.\d+)?)(\s*)(번째|번|문항|개|가지|회|명)?")
_STATIC_OK = {0.0, 100.0}                                    # '0~100' 같은 눈금 설명


def numbers_in(obj: Any) -> set[float]:
    """도구 결과 속 숫자를 모두 모은다(참/거짓 제외)."""
    out: set[float] = set()
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            out |= numbers_in(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out |= numbers_in(v)
    return out


def check_note(text: str, *, numbers: set[float], items: set[int], banned: list[str], tool_reads: int, shifted: set[int] = frozenset()) -> str | None:
    """글 검사. 통과하면 None, 아니면 사유 코드. (코드 규칙 — 모델을 부르지 않는다)
    shifted = list_shift 가 돌려준 '평소에서 벗어난 문항'. 있으면 글에 그 번호가 하나는 나와야 한다(있는 문항을 '없다'고 쓰는 오류를 막는다)."""
    body = (text or "").strip()
    if not body:
        return "EMPTY"
    if tool_reads < 1:
        return "NO_TOOL_READ"
    if any(w in body for w in banned):
        return "BANNED_WORD"
    mentioned: set[int] = set()
    for m in _NUM.finditer(body):
        prefix, tok, _, suffix = m.group(1), m.group(2), m.group(3), m.group(4)
        v = float(tok)
        if prefix or suffix in ("번", "번째", "문항"):
            if "." in tok or int(v) not in items:
                return "NUMBER_NOT_FROM_TOOL"
            mentioned.add(int(v))
        elif suffix in ("개", "가지", "회", "명"):
            continue
        elif not (v in _STATIC_OK or any(abs(v - a) < 1e-9 or ("." not in tok and v == round(a)) for a in numbers)):
            return "NUMBER_NOT_FROM_TOOL"
    if shifted and not (mentioned & shifted):
        return "SHIFT_NOT_MENTIONED"
    return None


_FEEDBACK = {
    "EMPTY": "글이 비어 있습니다. 도구 값으로 다시 서술하세요.",
    "NO_TOOL_READ": "도구를 읽지 않았습니다. 도구 값으로 서술하세요.",
    "BANNED_WORD": "쓰면 안 되는 낱말이 있습니다. 수치의 크기와 차이만 서술하세요.",
    "NUMBER_NOT_FROM_TOOL": "도구가 돌려주지 않은 숫자나 문항 번호가 있습니다. 도구가 돌려준 값만 그대로 쓰세요.",
    "SHIFT_NOT_MENTIONED": "list_shift가 평소에서 벗어난 문항({items})을 돌려줬는데 글에 없습니다. 그 문항 번호와 지표를 넣어 다시 서술하세요.",
}


class _State(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


class AffectAgent:
    """한 면접(세션)의 표정 수치를 읽고 설명 글을 만든다. 인스턴스 하나 = 한 번의 실행."""

    def __init__(self, connect: Callable, settings, session_id: int, llm):
        self.connect, self.S, self.sid, self.llm = connect, settings, session_id, llm
        self.max_tools = int(settings.get("affect.agent.max_tool_calls"))
        self.max_llm = int(settings.get("affect.agent.max_llm_calls"))
        self.tool_calls = 0
        self.llm_calls = 0
        self.calls: list[dict] = []                            # final_report_llm_call 로 남길 기록
        self.numbers: set[float] = set()
        self.items: set[int] = set()
        self.shifted: set[int] = set()                         # list_shift 가 돌려준 벗어난 문항
        self.tool_reads = 0
        self.error: str | None = None
        self.last_why: str | None = None                       # 마지막 글 검사 결과(None = 통과)
        self.text = ""
        self._lock = threading.Lock()
        self.tools = self._make_tools()
        self.graph = self._build()

    # ── 도구 (읽기 전용, 숫자만) ──
    def _take(self) -> bool:
        with self._lock:
            if self.tool_calls >= self.max_tools:
                return False
            self.tool_calls += 1
            return True

    def _give(self, res: dict) -> dict:
        with self._lock:
            self.numbers |= numbers_in(res)
            self.tool_reads += 1
        return res

    def _names(self, c) -> dict[str, str]:
        return {k: n for k, n in c.execute("SELECT key, name FROM affect_axis WHERE active").fetchall()}

    def _make_tools(self):
        me = self

        @tool
        def interview_traits() -> dict:
            """면접 전체의 표정 지표 5개(자신감·안정감·긴장·개방성·열정)의 평균과 표준편차(0~100). 얼굴이 충분히 잡힌 문항만 쓴 값이다."""
            if not me._take():
                return {"error": "TOOL_BUDGET: 도구 호출 한도를 넘었습니다"}
            with me.connect() as c:
                rows = c.execute("SELECT trait_name, value, sd, items FROM v_interview_affect_avg WHERE session_id=%s ORDER BY ord", (me.sid,)).fetchall()
            return me._give({"지표": {n: {"평균": round(float(v), 1), "표준편차": round(float(sd), 1)} for n, v, sd, _ in rows},
                             "쓴 문항 수": int(rows[0][3]) if rows else 0})

        @tool
        def list_shift() -> dict:
            """평소(이 면접의 평균)에서 크게 벗어난 문항: 문항 번호, 지표, 그 문항의 값, 평균, z 점수. 가장 큰 것부터 최대 5개."""
            if not me._take():
                return {"error": "TOOL_BUDGET: 도구 호출 한도를 넘었습니다"}
            thr = float(me.S.get("affect.list_shift_z"))
            with me.connect() as c:
                names = me._names(c)
                rows = c.execute("""SELECT item, trait, value, mean, z FROM v_interview_affect_trait_z
                                    WHERE session_id=%s AND NOT low_sample AND abs(z) >= %s ORDER BY abs(z) DESC, item LIMIT 5""", (me.sid, thr)).fetchall()
            out = [{"문항": int(i), "지표": names.get(t, t), "값": round(float(v), 1), "평균": round(float(m), 1), "z": round(float(z), 1)} for i, t, v, m, z in rows]
            with me._lock:
                me.items |= {r["문항"] for r in out}
                me.shifted |= {r["문항"] for r in out}
            return me._give({"벗어난 문항": out})

        @tool
        def pad_traits() -> dict:
            """면접 전체의 PAD 평균: 쾌(P)·각성(A)·지배(D), 각 -1~1. 지표 5개가 이 세 값에서 계산된다."""
            if not me._take():
                return {"error": "TOOL_BUDGET: 도구 호출 한도를 넘었습니다"}
            with me.connect() as c:
                r = c.execute("""SELECT avg(p.p), avg(p.a), avg(p.d), count(*) FROM interview_affect_pad p
                                 JOIN interview_affect a USING (session_id, item) WHERE p.session_id=%s AND NOT a.low_sample""", (me.sid,)).fetchone()
            if not r or not r[3]:
                return me._give({"쓴 문항 수": 0})
            return me._give({"쾌": round(float(r[0]), 2), "각성": round(float(r[1]), 2), "지배": round(float(r[2]), 2), "쓴 문항 수": int(r[3])})

        @tool
        def get_affect(item: int) -> dict:
            """한 문항의 얼굴 7감정 평균 확률(0~1)과 지표 5개(0~100). item = 문항 번호."""
            if not me._take():
                return {"error": "TOOL_BUDGET: 도구 호출 한도를 넘었습니다"}
            with me.connect() as c:
                names = me._names(c)
                a = c.execute("SELECT low_sample FROM interview_affect WHERE session_id=%s AND item=%s", (me.sid, item)).fetchone()
                if a is None:
                    return {"error": f"ITEM_NOT_FOUND: {item}번 문항의 수치가 없습니다"}
                emo = c.execute("SELECT axis, value FROM interview_affect_value WHERE session_id=%s AND item=%s AND modality='face'", (me.sid, item)).fetchall()
                tr = c.execute("SELECT trait, value FROM interview_affect_trait WHERE session_id=%s AND item=%s", (me.sid, item)).fetchall()
            with me._lock:
                me.items.add(int(item))
            return me._give({"문항": int(item), "표본 부족": bool(a[0]),
                             "감정": {names.get(k, k): round(float(v), 2) for k, v in emo},
                             "지표": {names.get(k, k): round(float(v), 1) for k, v in tr}})

        return [interview_traits, list_shift, pad_traits, get_affect]

    # ── 그래프: agent ⇄ tools (ToolNode, 분기는 코드) ──
    def _build(self):
        bound = self.llm.bind_tools(self.tools)
        tool_node = ToolNode(self.tools, handle_tool_errors=True)

        def agent(state: _State) -> dict:
            if self.llm_calls >= self.max_llm:
                return {"messages": [AIMessage(content="")]}
            self.llm_calls += 1
            n, t0 = self.llm_calls, time.time()
            h = hashlib.sha256(json.dumps([getattr(m, "content", "") if isinstance(m.content, str) else str(m.content) for m in state["messages"]], ensure_ascii=False).encode()).hexdigest()
            try:
                ai = bound.invoke(state["messages"])
            except LLMError:
                self.error = "LLM_ERROR"
                self.calls.append({"attempt": n, "input_hash": h, "latency_ms": int((time.time() - t0) * 1000), "fail_reason": "LLM_ERROR"})
                return {"messages": [AIMessage(content="")]}
            um = getattr(ai, "usage_metadata", None) or {}
            self.calls.append({"attempt": n, "input_hash": h, "latency_ms": int((time.time() - t0) * 1000),
                               "input_tokens": um.get("input_tokens"), "output_tokens": um.get("output_tokens")})
            return {"messages": [ai]}

        def check(state: _State) -> dict:                      # 글 검사(코드). 떨어지면 LLM 한도 안에서 사유를 알려 다시 쓰게 한다
            last = next((m for m in reversed(state["messages"]) if isinstance(m, AIMessage)), None)       # 가장 최근 모델 답
            self.text = last.content.strip() if last is not None and isinstance(last.content, str) else ""
            if self.error:
                self.last_why = self.error
                return {}
            self.last_why = check_note(self.text, numbers=self.numbers | _STATIC_OK, items=self.items, banned=list(self.S.get("affect.banned_words")),
                                       tool_reads=self.tool_reads, shifted=self.shifted)
            if self.last_why and self.llm_calls < self.max_llm and self.last_why in _FEEDBACK:
                return {"messages": [HumanMessage(content="검사에 실패했습니다. " + _FEEDBACK[self.last_why].format(items=", ".join(f"{i}번" for i in sorted(self.shifted))))]}
            return {}

        def route(state: _State) -> str:                       # 모델을 부르지 않는 분기: LLM 한도가 남았을 때만 도구로
            last = state["messages"][-1]
            return "tools" if isinstance(last, AIMessage) and last.tool_calls and self.llm_calls < self.max_llm else "check"

        def after_check(state: _State) -> str:                 # 검사 피드백이 붙었으면(마지막이 사람 메시지) 다시 쓰게 한다
            return "agent" if isinstance(state["messages"][-1], HumanMessage) else END

        g = StateGraph(_State)
        g.add_node("agent", agent)
        g.add_node("tools", tool_node)
        g.add_node("check", check)
        g.add_edge(START, "agent")
        g.add_conditional_edges("agent", route, {"tools": "tools", "check": "check"})
        g.add_edge("tools", "agent")
        g.add_conditional_edges("check", after_check, {"agent": "agent", END: END})
        return g.compile()

    def run(self) -> str:
        """글을 만들어 돌려준다(검사 통과 시). 통과하지 못하면 빈 글. 사유는 self.error."""
        msgs = [SystemMessage(content=SYSTEM.format(tools=self.max_tools)), HumanMessage(content=USER)]
        self.graph.invoke({"messages": msgs}, {"recursion_limit": 3 * self.max_llm + 3})
        if self.last_why:
            self.error = self.last_why
            return ""
        return self.text


def run_affect_agent(connect: Callable, settings, application_id: int, llm) -> str | None:
    """면접 끝 일괄: affect_compute 가 끝난 면접에 설명 글을 붙인다. 반환 = agent_status(done·numbers_only·failed·skipped), 대상이 아니면 None.
    이미 agent_status 가 있으면 아무것도 하지 않는다(재호출·재시도로 행이 늘지 않음). 실패해도 예외를 밖으로 내지 않고 수치만 남긴다."""
    with connect() as c:
        row = c.execute("""SELECT r.session_id, r.status, r.agent_status FROM interview_affect_run r
                           JOIN interview_session s USING (session_id) WHERE s.application_id=%s""", (application_id,)).fetchone()
    if row is None or row[1] != "done":
        return None
    sid, _, have = row
    if have:
        return have
    model = getattr(llm, "model", None) or getattr(llm, "model_name", None) or type(llm).__name__

    def finish(status: str, *, note: str | None = None, ag: AffectAgent | None = None, reason: str | None = None) -> str:
        with connect() as c, c.transaction():
            if note:
                c.execute("""INSERT INTO affect_note (session_id, item, body, model, prompt_version) VALUES (%s,NULL,%s,%s,%s)
                             ON CONFLICT (session_id, item) DO UPDATE SET body=EXCLUDED.body, model=EXCLUDED.model, prompt_version=EXCLUDED.prompt_version""",
                          (sid, note, model, PROMPT_VERSION))
            for k in (ag.calls if ag else []):
                c.execute("""INSERT INTO final_report_llm_call (application_id, node, attempt, provider, model, min_tier, input_hash, input_tokens, output_tokens, latency_ms, fail_reason)
                             VALUES (%s,'affect_agent',%s,'ollama',%s,0,%s,%s,%s,%s,%s)""",
                          (application_id, k["attempt"], model, k.get("input_hash"), k.get("input_tokens"), k.get("output_tokens"), k.get("latency_ms"), k.get("fail_reason") or (reason if k is ag.calls[-1] and status != "done" else None)))
            c.execute("""UPDATE interview_affect_run SET agent_status=%s, agent_model=%s, agent_tool_calls=%s, agent_llm_calls=%s WHERE session_id=%s""",
                      (status, model if ag else None, ag.tool_calls if ag else None, ag.llm_calls if ag else None, sid))
        return status

    try:
        if settings.get("llm.affect_agent_route") != "onprem":                  # 온프레미스가 아니면 돌리지 않는다(DB 규칙과 같음)
            return finish("skipped")
        with connect() as c:
            usable = c.execute("SELECT count(*) FROM interview_affect WHERE session_id=%s AND NOT low_sample", (sid,)).fetchone()[0]
        if not usable:                                                          # 설명할 수치가 없다
            return finish("skipped")
        ag = AffectAgent(connect, settings, sid, llm)
        try:
            note = ag.run()
        except Exception:                                                       # noqa: BLE001  (모델·도구 오류 → 수치만)
            return finish("failed", ag=ag, reason="AGENT_ERROR")
        return finish("done", note=note, ag=ag) if note else finish("numbers_only", ag=ag, reason=ag.error)
    except Exception:                                                           # noqa: BLE001  (저장 실패 등 — 면접 결과에 영향 없음)
        return None
