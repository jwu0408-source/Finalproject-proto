"""S1 출제 에이전트 (AGENT_LEAD_S1, CLAUDE.md §1-1 실험 예외). 코딩 3번 준비의 '안쪽 흐름'을 에이전트가 고른다.

S1.grade(코드) → a_init → interviewer(LLM) ⇄ tools(ToolNode) → … → S1.wait_ct_end → finalize(코드)
                                 └ 시간·예산·형식 때문에 못 하면 → a_rule(남은 단계를 규칙판 노드로 대신) → S1.wait_ct_end

- 등급은 코드(S1.grade)가 이미 정했다. 에이전트는 바꿀 수 없다(도구에 등급 칸 없음).
- 도구는 규칙판 노드(review_12·hyde·retrieve·critic·generate·cross_verify)를 그대로 부른다. 출력 행(coding_result·coding_review·coding_attempt)은 규칙판과 같은 모양이다.
- 넘으면 안 되는 선은 도구 안과 State 카운터에서 막고 거절 사유를 돌려준다:
  · 최종 3번은 verify_problem을 통과한 문제이거나 같은 등급 대체 문제뿐이다(배정은 검증 통과·대체 선택 때만 일어남, DB ATTEMPT_NOT_APPROVED도 그대로).
  · 출제 1회 + 수정 1회(coding.editor_rewrites). 수정은 검증 실패 뒤에만. 검증 안 한 문제 위에 새로 출제 불가.
  · critic은 규칙(critic_rule)이 '근거 없음'으로 판정했을 때 1회만, 그리고 그 경우엔 critic을 거치지 않고 출제할 수 없다(CT-18 계약).
  · 출제 근거 문서는 검색 Top 3 안의 것만. 출제 프롬프트에 들어가는 문서는 tier 3(CT-19, 규칙판 related_docs 그대로).
  · LLM 호출 상한 6회(coding.s1_llm_limit, 리뷰 포함·마무리 제외)는 규칙판 call()의 코드 카운터. 에이전트 자신의 호출은 coding.agent.llm_total.
  · 시간 상한(coding.agent.wait_cap_s, NFR-CT-06 계정주 11-12 = 480초). 닿으면 즉시 규칙판 경로(a_rule).
- 에이전트(외부 API)가 보는 것: 등급·점수·가린 요약(알고리즘 이름·약점 태그·품질 수준), 문서 ID·유형·제목, 검사 결과. 지원자 코드·설명·문서 본문·출제 원문은 안 본다.
- 에이전트가 한 일은 coding_result.s1_trace.agent(기존 JSON 칸)에만 남긴다. 새 DB 칸 없음.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Annotated, Callable

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState, ToolNode
from langgraph.types import Command

from interview_app.config import Settings
from interview_app.llm.providers import AuthError, LLMError
from interview_app.llm.tool_chat import GuardViolation
from interview_app.s1.engine import problems as PR

PROMPT = Path(__file__).resolve().parent / "agent_prompt.md"
_TRUE = {"1", "true", "on", "yes"}
LISTS = ("event_flags", "fallback_flags", "llm_calls", "steps", "verify_errors")


def agent_on(settings: Settings) -> bool:
    """AGENT_LEAD_S1이 켜졌는가. 환경변수만 본다(기본 꺼짐)."""
    return os.environ.get("AGENT_LEAD_S1", "").strip().lower() in _TRUE


def graph_version(settings: Settings) -> str:
    return settings.get("coding.agent.graph_version") if agent_on(settings) else settings.get("coding.graph_version")


def new_ag() -> dict:
    return {"tool_calls": 0, "rejects": [], "llm_calls": 0, "nudges": 0, "fallbacks": [], "decisions": [], "errors": [],
            "searches": 0, "tokens_in": 0, "tokens_out": 0, "llm_seconds": 0.0, "rule_steps": []}


def summary(st: dict) -> dict:
    ag = st.get("ag") or {}
    return {"tool_calls": ag.get("tool_calls", 0), "llm_calls": ag.get("llm_calls", 0), "rejects": ag.get("rejects", []),
            "rejects_count": len(ag.get("rejects", [])), "fallbacks": ag.get("fallbacks", []), "errors": ag.get("errors", []),
            "decisions": ag.get("decisions", []), "rule_steps": ag.get("rule_steps", []), "tokens_in": ag.get("tokens_in", 0),
            "tokens_out": ag.get("tokens_out", 0), "llm_seconds": round(ag.get("llm_seconds", 0.0), 1),
            "elapsed_s": round(time.time() - st["ag_t0"], 1) if st.get("ag_t0") else None}


def _lvl(x) -> str | None:
    return x if x in ("상", "중", "하") else None


def review_view(rev: dict | None) -> dict:
    """에이전트에게 돌려주는 리뷰: 알고리즘 이름·약점 태그(허용 목록)·품질 수준만. 서술·코드 인용·실패 그룹 글은 안 준다."""
    rev = rev or {}
    s = rev.get("summary") or {}
    return {"algorithms": [str(a)[:50] for a in (s.get("algorithms") or [])[:5]], "weakness_tags": list(s.get("weakness_tags") or [])[:3],
            "strengths": [str(a)[:50] for a in (s.get("strengths") or [])[:3]],
            "quality": {k: _lvl(((rev.get(k) or {}).get("skill") or {}).get("level")) for k in ("q1", "q2")}}


class Agent:
    def __init__(self, settings: Settings, nodes: dict[str, Callable], llm):
        self.settings, self.nodes, self.cfg = settings, nodes, settings.get("coding.agent")
        self.max_gen = settings.get("coding.editor_rewrites") + 1
        self.tools = self._make_tools()
        self.tool_node = ToolNode(self.tools, handle_tool_errors=True)
        self.llm = llm.bind_tools(self.tools)

    # ── 도우미 ──
    def elapsed(self, st: dict) -> float:
        return time.time() - st["ag_t0"] if st.get("ag_t0") else 0.0

    def _cmd(self, st: dict, call_id: str, name: str, args: dict, payload: dict, ok: bool = True, update: dict | None = None,
             reason: str | None = None, decision: dict | None = None) -> Command:
        ag = dict(st.get("ag") or new_ag())
        ag["tool_calls"] += 1
        if not ok:
            ag["rejects"] = list(ag["rejects"]) + [{"tool": name, "reason": reason, "args": {k: v for k, v in args.items() if v is not None}}]
        elif decision is not None:
            ag["decisions"] = list(ag["decisions"]) + [{"tool": name, **decision}]
        upd = {"messages": [ToolMessage(content=json.dumps(payload, ensure_ascii=False), tool_call_id=call_id)]}
        upd.update(update or {})
        upd["ag"] = ag
        return Command(update=upd)

    def _reject(self, st, call_id, name, args, reason) -> Command:
        return self._cmd(st, call_id, name, args, {"ok": False, "rejected": reason}, ok=False, reason=reason)

    def _over_time(self, st: dict) -> str | None:
        return f"시간 상한({self.cfg['wait_cap_s']}초)에 닿았습니다. 더 진행하지 않고 규칙판 경로로 넘어갑니다." if self.elapsed(st) >= self.cfg["wait_cap_s"] else None

    # ── 도구 ──
    def _make_tools(self):
        A, N = self, self.nodes
        max_gen = self.max_gen

        @tool
        def review_code(state: Annotated[dict, InjectedState] = None, tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """지원자가 낸 1번·2번 코드를 리뷰한다(두 코드를 한 번에, LLM 1회). 알고리즘 이름·약점 태그·코드 품질 수준을 돌려준다. 코드 원문과 설명은 보이지 않는다.
            맨 먼저 한 번만 부른다."""
            if state.get("review"):
                return A._reject(state, tool_call_id, "review_code", {}, "이미 리뷰했습니다.")
            if (why := A._over_time(state)):
                return A._reject(state, tool_call_id, "review_code", {}, why)
            upd = N["review_12"](state)
            rv = upd["review"]
            failed = "review_failed" in (upd.get("fallback_flags") or [])
            payload = {"ok": not failed, **review_view(rv)}
            if failed:
                payload["note"] = "리뷰 호출에 실패해 요약이 비었습니다. 약점 정보 없이 계속할 수 있습니다."
            return A._cmd(state, tool_call_id, "review_code", {}, payload, update=upd, decision={"failed": failed})

        @tool
        def make_hyde(state: Annotated[dict, InjectedState] = None, tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """검색 전용 가상 설명서(HyDE)를 만든다(LLM 1회, 선택). 검색 질의에만 쓰이고 출제 프롬프트에는 들어가지 않는다. search_units 전에만 부를 수 있다."""
            if not state.get("review"):
                return A._reject(state, tool_call_id, "make_hyde", {}, "먼저 review_code를 부르세요.")
            if state.get("retrieval"):
                return A._reject(state, tool_call_id, "make_hyde", {}, "이미 검색했습니다. HyDE는 검색 전에만 만들 수 있습니다.")
            if any(x["step"] == "S1.hyde" for x in (state.get("steps") or [])):
                return A._reject(state, tool_call_id, "make_hyde", {}, "이미 HyDE를 만들었습니다.")
            if (why := A._over_time(state)):
                return A._reject(state, tool_call_id, "make_hyde", {}, why)
            upd = N["hyde"](state)
            ok = bool(upd.get("hyde"))
            return A._cmd(state, tool_call_id, "make_hyde", {}, {"ok": ok, "chars": len(upd.get("hyde") or "")}, update=upd, decision={"ok": ok})

        @tool
        def search_units(query: str | None = None, state: Annotated[dict, InjectedState] = None,
                         tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """회사 단위 코드·직군 JD 문서에서 3번 출제 근거를 찾는다(직무·문서 종류 필터는 도구가 강제, RRF 상위 3). 문서 ID·유형·제목과
            critic이 필요한지(critic_required)를 돌려준다. 문서 본문은 보이지 않는다. 최대 2번.

            Args:
                query: 기본 질의(리뷰 요약·HyDE·틀린 문제 유형)에 덧붙일 말(선택, 120자까지). 예: 보강하고 싶은 알고리즘 유형.
            """
            args = {"query": query}
            if not state.get("review"):
                return A._reject(state, tool_call_id, "search_units", args, "먼저 review_code를 부르세요.")
            ag = state.get("ag") or new_ag()
            if ag.get("searches", 0) >= A.cfg["search_max"]:
                return A._reject(state, tool_call_id, "search_units", args, f"검색은 최대 {A.cfg['search_max']}번입니다.")
            if state.get("ag_pending") or state.get("gen_attempts"):
                return A._reject(state, tool_call_id, "search_units", args, "출제를 시작한 뒤에는 다시 검색할 수 없습니다.")
            if (why := A._over_time(state)):
                return A._reject(state, tool_call_id, "search_units", args, why)
            st2 = {**state, "ag_query": (query or "").strip()[:120]}
            upd = N["retrieve"](st2)
            rt, cc = upd["retrieval"], upd["critic_check"]
            ag2 = dict(ag)
            ag2["searches"] = ag.get("searches", 0) + 1
            items = [{"doc_id": x["id"], "kind": x["kind"], "types": x["types"], "title": x["title"]} for x in rt["top"]]
            payload = {"ok": bool(items), "results": items, "critic_required": bool(cc.get("run")), "critic_reason": str(cc.get("reason"))[:160]}
            if not items:
                payload["note"] = "검색 결과가 없습니다. critic을 거쳐 회사 문서 없이 출제하거나 use_fallback을 쓸 수 있습니다."
            upd["ag_query"] = st2["ag_query"]
            cmd = A._cmd({**state, "ag": ag2}, tool_call_id, "search_units", args, payload, update=upd,
                         decision={"query": (query or "")[:80], "top": [x["id"] for x in rt["top"]], "critic_required": bool(cc.get("run"))})
            return cmd

        @tool
        def run_critic(state: Annotated[dict, InjectedState] = None, tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """검색 근거가 없을 때 코드와 채점 결과로 리뷰를 보완한다(LLM 1회). search_units가 critic_required=true라고 한 경우에만 부를 수 있고 한 번만 된다."""
            if not state.get("retrieval"):
                return A._reject(state, tool_call_id, "run_critic", {}, "먼저 search_units를 부르세요.")
            if not (state.get("critic_check") or {}).get("run"):
                return A._reject(state, tool_call_id, "run_critic", {}, "검색 근거가 있어 critic이 필요하지 않습니다(critic_required=false).")
            if state.get("critic") is not None:
                return A._reject(state, tool_call_id, "run_critic", {}, "이미 critic을 실행했습니다.")
            if (why := A._over_time(state)):
                return A._reject(state, tool_call_id, "run_critic", {}, why)
            upd = N["critic"](state)
            c = upd["critic"]
            payload = {"ok": "error" not in c, "weakness_tags": [t for t in (c.get("weakness_tags") or [])][:3]}
            return A._cmd(state, tool_call_id, "run_critic", {}, payload, update=upd, decision={"ok": "error" not in c})

        def _written(state, upd, call_id, name, args, decision):
            spec = upd.get("spec")
            payload = {"ok": bool(spec), "problem_id": f"llm-{state['application_id']}", "attempt": upd.get("gen_attempts"),
                       "type": upd.get("q3_type"), "type_reason": upd.get("type_reason")}
            if spec:
                payload["title"] = str(spec.get("title", ""))[:60]
                payload["note"] = "출제했습니다. verify_problem으로 검증하세요. 검증을 통과해야 3번으로 배정됩니다."
            else:
                payload["note"] = "출제 호출이 실패했습니다. verify_problem을 부르면 규칙대로 다음 단계(수정 또는 대체 문제)로 갑니다."
            update = {**upd, "ag_pending": True}
            return A._cmd(state, call_id, name, args, payload, update=update, decision=decision)

        @tool
        def write_problem(doc_ids: list[str] | None = None, state: Annotated[dict, InjectedState] = None,
                          tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """3번 문제를 출제한다(LLM 1회). 근거는 search_units 결과 중 단위 코드 문서 ID(주지 않으면 결과 전부). 출제 프롬프트에는 공개 문서(tier 3)만 들어간다.
            critic_required=true였다면 run_critic을 먼저 해야 한다. 최초 출제는 한 번만이고, 검증 실패 뒤의 수정은 fix_problem을 쓴다.

            Args:
                doc_ids: 근거로 쓸 문서 ID(search_units 결과 안에서만).
            """
            args = {"doc_ids": doc_ids}
            if not state.get("retrieval"):
                return A._reject(state, tool_call_id, "write_problem", args, "먼저 search_units를 부르세요.")
            if state.get("verify_ok"):
                return A._reject(state, tool_call_id, "write_problem", args, "이미 3번이 배정됐습니다.")
            if state.get("gen_attempts"):
                return A._reject(state, tool_call_id, "write_problem", args, "이미 출제했습니다. 검증 실패 뒤의 수정은 fix_problem을 쓰세요.")
            cc = state.get("critic_check") or {}
            if cc.get("run") and state.get("critic") is None:
                return A._reject(state, tool_call_id, "write_problem", args, "근거가 없어 critic이 필요합니다. run_critic을 먼저 부르세요.")
            if (why := A._over_time(state)):
                return A._reject(state, tool_call_id, "write_problem", args, why)
            top = state["retrieval"].get("top") or []
            top_ids = {x["id"] for x in top}
            if doc_ids:
                bad = [d for d in doc_ids if d not in top_ids]
                if bad:
                    return A._reject(state, tool_call_id, "write_problem", args, f"검색 결과에 없는 문서 ID입니다: {', '.join(map(str, bad))[:100]}")
            chosen = [x["id"] for x in top if (not doc_ids or x["id"] in doc_ids)] if not cc.get("run") else []
            rt = dict(state["retrieval"])
            rt["_related"] = {k: v for k, v in (rt.get("_related") or {}).items() if k in chosen}
            st2 = {**state, "docs": chosen, "retrieval": rt}
            upd = N["generate"](st2)
            upd["docs"] = chosen
            return _written(state, upd, tool_call_id, "write_problem", args, {"docs": chosen, "attempt": upd.get("gen_attempts")})

        @tool
        def fix_problem(problem_id: str, reason: str | None = None, state: Annotated[dict, InjectedState] = None,
                        tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """검증에 실패한 문제를 고쳐 다시 출제한다(LLM 1회, 에디터 수정). 검증 실패 뒤에만, 한 번만 된다. 실패 원인은 코드가 검증 결과에서 가져와 함께 넣는다.

            Args:
                problem_id: write_problem이 돌려준 problem_id.
                reason: 고칠 때 덧붙일 한 줄(선택, 200자까지).
            """
            args = {"problem_id": problem_id, "reason": reason}
            if problem_id != f"llm-{state['application_id']}":
                return A._reject(state, tool_call_id, "fix_problem", args, "problem_id가 맞지 않습니다.")
            if state.get("verify_ok"):
                return A._reject(state, tool_call_id, "fix_problem", args, "이미 3번이 배정됐습니다.")
            if state.get("ag_pending") or not state.get("gen_attempts"):
                return A._reject(state, tool_call_id, "fix_problem", args, "검증하지 않은 문제가 있거나 아직 출제하지 않았습니다. 수정은 verify_problem이 실패한 뒤에만 할 수 있습니다.")
            if state["gen_attempts"] >= max_gen:
                return A._reject(state, tool_call_id, "fix_problem", args, "수정 횟수를 모두 썼습니다. use_fallback을 부르세요.")
            if (why := A._over_time(state)):
                return A._reject(state, tool_call_id, "fix_problem", args, why)
            fb = (state.get("gen_feedback") or "") + ((" | 보완 요청: " + reason.strip()[:200]) if reason and reason.strip() else "")
            upd = N["generate"]({**state, "gen_feedback": fb})
            return _written(state, upd, tool_call_id, "fix_problem", args, {"attempt": upd.get("gen_attempts"), "reason": (reason or "")[:120]})

        @tool
        def verify_problem(problem_id: str, state: Annotated[dict, InjectedState] = None,
                           tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """출제한 문제를 교차 검증한다(정답 풀이 두 개·완전탐색·틀린 풀이로 케이스 100개를 만들어 확인). 통과하면 3번으로 배정되고 준비가 끝난다.
            실패하면 이유를 돌려준다. 수정 횟수를 모두 쓴 뒤의 실패는 코드가 같은 등급 대체 문제로 배정한다.

            Args:
                problem_id: write_problem이 돌려준 problem_id.
            """
            args = {"problem_id": problem_id}
            if problem_id != f"llm-{state['application_id']}":
                return A._reject(state, tool_call_id, "verify_problem", args, "problem_id가 맞지 않습니다.")
            if not state.get("ag_pending"):
                return A._reject(state, tool_call_id, "verify_problem", args, "검증할 출제가 없습니다. write_problem 또는 fix_problem을 먼저 하세요.")
            upd = N["cross_verify"](state)
            upd["ag_pending"] = False
            q3 = upd.get("q3") or {}
            if upd.get("verify_ok"):
                src = q3.get("source")
                payload = {"ok": True, "verified": src == "llm", "assigned": q3.get("pid"), "source": src,
                           "note": "검증을 통과해 3번으로 배정됐습니다." if src == "llm" else "수정 횟수를 모두 써 같은 등급 대체 문제가 배정됐습니다."}
                upd["ag_done"] = True
            else:
                err = (upd.get("verify_errors") or [{}])[-1].get("error", "")
                payload = {"ok": True, "verified": False, "error": str(err)[:300], "note": "검증에 실패했습니다. fix_problem(1회) 또는 use_fallback을 고르세요."}
            return A._cmd(state, tool_call_id, "verify_problem", args, payload, update=upd,
                          decision={"verified": bool(upd.get("verify_ok")) and q3.get("source") == "llm", "assigned": q3.get("pid")})

        @tool
        def use_fallback(reason: str, state: Annotated[dict, InjectedState] = None, tool_call_id: Annotated[str, InjectedToolCallId] = "") -> Command:
            """미리 검증된 같은 등급의 대체 문제를 3번으로 배정하고 준비를 끝낸다. 출제·검증이 어렵다고 판단할 때 쓴다.

            Args:
                reason: 대체하는 이유(한 문장).
            """
            args = {"reason": reason}
            if state.get("verify_ok"):
                return A._reject(state, tool_call_id, "use_fallback", args, "이미 3번이 배정됐습니다.")
            st2 = {**state, "spec": None, "gen_attempts": max_gen, "gen_feedback": f"에이전트가 대체 문제를 선택: {(reason or '')[:120]}",
                   "type_reason": state.get("type_reason") or "대체 문제 (출제 전에 에이전트가 선택)"}
            upd = N["cross_verify"](st2)
            upd["ag_pending"] = False
            upd["ag_done"] = True
            return A._cmd(state, tool_call_id, "use_fallback", args, {"ok": True, "assigned": (upd.get("q3") or {}).get("pid")}, update=upd,
                          decision={"reason": (reason or "")[:120], "assigned": (upd.get("q3") or {}).get("pid")})

        return [review_code, make_hyde, search_units, run_critic, write_problem, fix_problem, verify_problem, use_fallback]

    # ── 노드 ──
    def system_prompt(self) -> str:
        return PROMPT.read_text(encoding="utf-8").replace("{{max_gen}}", str(self.max_gen)).replace("{{wait_cap}}", str(self.cfg["wait_cap_s"]))

    def context(self, st: dict) -> str:
        r = st["res12"]
        wrong = [PR.TYPE_NAMES.get(PR.get(r[no]["pid"])["type"]) for no in ("1", "2") if r[no].get("partial", 100) < 100]
        boost = st.get("boost")
        return ("## 응시자 (코드가 정한 값, 바꿀 수 없음)\n"
                f"- 직무: {st.get('job')}\n- 3번 등급: {PR.TIER[st['level']]} (평균 {st['avg']:.1f}" + (f", 기본 {PR.TIER[st['base_level']]}에서 상향 — {'; '.join(boost.get('reasons') or [])[:160]}" if boost else "") + ")\n"
                f"- 1번 부분 점수 {r['1']['partial']}, 2번 {r['2']['partial']}\n"
                f"- 틀린 문제의 알고리즘 유형: {', '.join(w for w in wrong if w) or '없음(모두 정답)'}\n\n"
                "준비를 시작하세요.")

    def a_init(self, st: dict) -> dict:
        return {"messages": [SystemMessage(content=self.system_prompt()), HumanMessage(content=self.context(st))], "ag": new_ag(),
                "ag_active": True, "ag_t0": time.time(), "ag_done": False, "ag_fallback": False, "ag_pending": False}

    def _fallback(self, ag: dict, why: str) -> dict:
        ag["fallbacks"] = list(ag["fallbacks"]) + [{"why": why}]
        return {"ag": ag, "ag_fallback": True}

    def interviewer(self, st: dict) -> dict:
        cfg = self.cfg
        ag = dict(st.get("ag") or new_ag())
        if self.elapsed(st) >= cfg["wait_cap_s"]:
            return self._fallback(ag, f"시간 상한 {cfg['wait_cap_s']}초")
        if ag["llm_calls"] >= cfg["llm_total"]:
            return self._fallback(ag, "에이전트 LLM 호출 상한")
        t0 = time.time()
        try:
            ai: AIMessage = self.llm.invoke(st["messages"])
        except AuthError:
            raise
        except (LLMError, GuardViolation) as e:
            ag["errors"] = list(ag["errors"]) + [{"type": type(e).__name__, "msg": str(e)[:160]}]
            return self._fallback(ag, f"에이전트 호출 실패: {type(e).__name__}")
        ag["llm_calls"] += 1
        ag["llm_seconds"] = ag.get("llm_seconds", 0.0) + (time.time() - t0)
        for r in getattr(self.llm, "trace", [])[-1:]:
            ag["tokens_in"] += r.get("tokens_in") or 0
            ag["tokens_out"] += r.get("tokens_out") or 0
        if not ai.tool_calls:
            ag["nudges"] += 1
            if ag["nudges"] > cfg["nudge_max"]:
                return self._fallback(ag, "도구를 호출하지 않음")
            return {"messages": [ai, HumanMessage(content="도구를 호출해 진행하세요. 글로만 답하지 마세요.")], "ag": ag}
        return {"messages": [ai], "ag": ag, "ag_fallback": False}

    def route_interviewer(self, st: dict) -> str:
        if st.get("ag_fallback"):
            return "a_rule"
        last = st["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else "interviewer"

    def route_tools(self, st: dict) -> str:
        return "S1.wait_ct_end" if st.get("ag_done") else "interviewer"

    def a_rule(self, st: dict) -> dict:
        """에이전트가 못 끝낸 3번 준비를 규칙판 노드로 마저 한다(규칙판과 같은 순서). 기록: ag.rule_steps, fallback_flags에 agent_rule_path."""
        N = self.nodes
        s = dict(st)
        out: dict = {k: [] for k in LISTS}
        done: list[str] = []

        def run(name: str, fn: Callable) -> None:
            u = fn(s)
            for k, v in u.items():
                if k in LISTS:
                    out[k] += v
                    s[k] = list(s.get(k) or []) + list(v)
                else:
                    out[k] = s[k] = v
            done.append(name)

        if not s.get("review"):
            run("review_12", N["review_12"])
        if not s.get("retrieval"):
            if not any(x["step"] == "S1.hyde" for x in (s.get("steps") or [])):
                run("hyde", N["hyde"])
            run("retrieve", N["retrieve"])
        if (s.get("critic_check") or {}).get("run", not (s.get("retrieval") or {}).get("top")) and s.get("critic") is None:
            run("critic", N["critic"])
        while not s.get("verify_ok"):
            if not s.get("ag_pending"):
                run("generate", N["generate"])
                s["ag_pending"] = True
            run("cross_verify", N["cross_verify"])
            s["ag_pending"] = False
        ag = dict(s.get("ag") or new_ag())
        ag["rule_steps"] = done
        out.pop("ag_pending", None)
        out["fallback_flags"] = out["fallback_flags"] + ["agent_rule_path"]
        return {**{k: v for k, v in out.items() if v != []}, "ag": ag, "ag_pending": False, "ag_done": True, "ag_fallback": False}
