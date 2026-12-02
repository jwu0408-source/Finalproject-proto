"""S1 서브그래프: 코딩 3번 준비 (코딩 TRD 5·9장, 10_architecture §4). coding_lab/app/s1.py를 PostgresSaver·DB 0020·라우터 LLM 위로 옮긴 판.

wait_ct2 ⏸ → grade(코드 규칙, LLM·검색 0회) → review_12 → hyde → retrieve ─┬→ generate → cross_verify ─┬→ wait_ct_end ⏸ → finalize
                                                                          └→ critic ↗                 └→ (1회 실패) generate / (2회 실패) 같은 등급 대체 문제

규칙 (CLAUDE.md §1)
- 등급은 코드가 정한다(에이전트·LLM은 바꿀 수 없다). 3번 배정 등급과 q3_grade는 같다(DB가 다르면 거부).
- LLM 호출 상한 6회(리뷰 포함, 마무리 3번 리뷰 제외)는 코드 카운터. 넘으면 그 단계를 건너뛰고 대체 경로로 간다.
- LLM 실패는 그래프를 멈추지 않고 대체 경로 + fallback_flags. 401·403(AuthError)만 멈춘다.
- interrupt 노드(wait_*)는 부작용이 없다. 사건은 phase 검사 + pydantic. 문항 결과는 사건이 아니라 RDB(coding_submission)에서 읽는다.
- 저장은 같은 키로 덮어쓴다. applications.status는 이 그래프가 바꾸지 않는다(코딩 → 화상 전이는 메인 그래프의 코드 노드).
- HyDE·코드 원문은 출제 프롬프트에 넣지 않는다(CT-16). 출제 입력에는 tier 3 문서만(CT-19, retrieve.related_docs).
"""
from __future__ import annotations

import json
import operator
import random
import time
from typing import Annotated, Callable, Literal, TypedDict

import psycopg
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ValidationError

from interview_app.config import Settings
from interview_app.graph.checkpoint import thread_config
from interview_app.llm.providers import AuthError
from interview_app.s1 import agent as AG, exam, rules as R, retrieve as RT
from interview_app.s1.engine import critic_rule, db0020 as D20, prompts, problems as PR, verify as VF
from interview_app.s1.llm import LLMError, S1LLM
from interview_app.s1.problem_store import rows_for, save_problem

PHASE_CT = "CT"


class Ct2Done(BaseModel):
    phase: Literal["CT"]
    event: Literal["ct2_done"]


class Ct3Done(BaseModel):
    phase: Literal["CT"]
    event: Literal["ct3_done"]


class State(TypedDict, total=False):
    graph_version: str
    application_id: str            # = thread_id
    job: str | None
    res12: dict
    base_level: str
    level: str
    boost: dict | None
    avg: float
    review: dict
    hyde: str
    retrieval: dict
    critic: dict
    critic_check: dict
    docs: list
    related_doc_ids: list
    q3_type: str
    type_reason: str
    spec: dict | None
    gen_feedback: str
    gen_attempts: int
    verify_ok: bool
    q3: dict
    q3_result: dict
    final: dict
    event_flags: Annotated[list, operator.add]
    fallback_flags: Annotated[list, operator.add]
    llm_calls: Annotated[list, operator.add]
    steps: Annotated[list, operator.add]
    verify_errors: Annotated[list, operator.add]
    # AGENT_LEAD_S1 (추가만): 꺼져 있으면 쓰이지 않는다
    messages: Annotated[list, add_messages]
    ag: dict
    ag_active: bool
    ag_t0: float
    ag_done: bool
    ag_fallback: bool
    ag_pending: bool
    ag_query: str


class GraphVersionMismatch(RuntimeError):
    pass


def _step(name: str, status: str, detail: str = "") -> list:
    return [{"step": name, "status": status, "detail": detail[:300], "at": time.time()}]


def build_s1_graph(settings: Settings, *, connect: Callable[[], psycopg.Connection], llm: S1LLM, embedder=None, checkpointer=None, agent_llm=None):
    cap = settings.get("coding.s1_llm_limit")
    max_gen = settings.get("coding.editor_rewrites") + 1               # 출제 1회 + 에디터 수정 1회 = 2회차까지

    def call(state: State, tier: str, prompt: str, as_json: bool, step: str):
        if len(state.get("llm_calls") or []) >= cap and step != "S1.finalize":
            raise LLMError("cap", f"3번 준비 LLM 호출 상한 {cap}회 초과 (NFR-CT-08)")
        r = llm.call(tier, prompt, as_json, step)
        return r, [{"step": step, **r.info()}]

    def app_id(state: State) -> int:
        return int(state["application_id"])

    # ---------------- 사건 대기 ⏸ (부작용 없음) ----------------
    def wait_ct2(state: State) -> dict:
        v = interrupt({"wait": "ct2", "phase": PHASE_CT, "application_id": state["application_id"]})
        try:
            Ct2Done.model_validate(v)
        except ValidationError:                                          # 다른 단계 사건·틀린 형식: 무시하고 기록, 다시 대기
            return {"event_flags": [f"wait_ct2:ignored_event(phase={v.get('phase') if isinstance(v, dict) else None})"]}
        with connect() as conn:
            res12 = exam.res12(conn, app_id(state))                       # 원본은 RDB: 마지막 제출을 읽는다
        return {"res12": res12}

    def after_wait_ct2(state: State) -> str:
        return "S1.grade" if state.get("res12") else "wait_ct2"

    # ---------------- S1 ----------------
    def grade(state: State) -> dict:
        r = state["res12"]
        avg = (r["1"]["partial"] + r["2"]["partial"]) / 2
        base = R.level_of(avg)
        boost = R.boost_check(avg, base, r)
        level = boost["to"] if boost else base
        return {"avg": avg, "base_level": base, "level": level, "boost": boost, "job": state.get("job"),
                "steps": _step("S1.grade", "done", f"평균 {avg:.1f} → {PR.TIER[base]}" + (f" → 상향 {PR.TIER[level]}" if boost else ""))}

    def review_12(state: State) -> dict:
        r = state["res12"]
        parts = [R.code_part(no, PR.get(r[no]["pid"]), r[no]) for no in ("1", "2")]
        try:
            res, calls = call(state, "default", prompts.review_12(parts, (state.get("boost") or {}).get("reasons")), True, "S1.review_12")
            rev = res.data
            if not isinstance(rev, dict) or "summary" not in rev:
                raise ValueError("리뷰 형식 오류")
            s = rev["summary"]
            s["weakness_tags"] = [t for t in (s.get("weakness_tags") or []) if t in prompts.WEAK][:3]
            return {"review": rev, "llm_calls": calls, "steps": _step("S1.review_12", "done", res.provider)}
        except AuthError:
            raise
        except Exception as e:  # noqa
            return {"review": {"summary": {"algorithms": [], "failed_groups": "", "weakness_tags": []}, "error": str(e)[:300]},
                    "fallback_flags": ["review_failed"], "steps": _step("S1.review_12", "fail", str(e))}

    def hyde(state: State) -> dict:
        try:
            res, calls = call(state, "quick", prompts.hyde_neutral(state["review"]["summary"], state.get("job")), False, "S1.hyde")
            return {"hyde": res.text.strip()[:2000], "llm_calls": calls, "steps": _step("S1.hyde", "done", res.provider)}
        except AuthError:
            raise
        except Exception as e:  # noqa
            return {"hyde": "", "fallback_flags": ["hyde_failed"], "steps": _step("S1.hyde", "fail", str(e))}

    def retrieve(state: State) -> dict:
        try:
            with connect() as conn:
                need = RT.need_terms(state["res12"]) + ([state["ag_query"]] if state.get("ag_query") else [])      # ag_query: AGENT_LEAD_S1이 덧붙인 질의(꺼져 있으면 없음)
                r = RT.retrieve(conn, settings, embedder, state.get("job"), state.get("hyde") or "", state["review"]["summary"], need)
                cc = critic_rule.check(state["res12"], r["top"], RT.unit_types(conn), settings.get("coding.critic_wrong"),
                                       settings.get("coding.critic_count"))
        except Exception as e:  # noqa  임베딩 모델 로딩 실패 등 → 검색 없이 출제(critic 경로)
            r = {"top": [], "nrrf": 0.0, "flags": ["search_error"], "error": str(e)[:300], "query": {}, "candidates": []}
            cc = {"rule": None, "run": True, "reason": f"검색 오류: {str(e)[:120]}", "overlap": [], "wrong_types": [], "top_types": [],
                  "needs_unit_types": [], "combos": {}}
        bad = [f for f in r.get("flags", []) if f in ("no_corpus", "search_error")]
        return {"retrieval": r, "critic_check": cc, "docs": [x["id"] for x in r["top"]], "fallback_flags": bad,
                "steps": _step("S1.retrieve", "done", f"Top {len(r['top'])} · critic {'실행' if cc['run'] else '생략'} ({cc['reason']})")}

    def route_after_retrieve(state: State) -> str:
        return "S1.critic" if (state.get("critic_check") or {}).get("run", not state["retrieval"]["top"]) else "S1.generate"

    def critic(state: State) -> dict:
        """근거 문서가 없을 때 코드·채점 결과로 리뷰를 보완 (1회, '문서 근거 없음', 등급 신호에 미사용, CT-18)"""
        r = state["res12"]
        parts = [R.code_part(no, PR.get(r[no]["pid"]), r[no]) for no in ("1", "2")]
        grading = {no: {"groups": r[no].get("groups"), "cnt": r[no].get("cnt"), "partial": r[no].get("partial")} for no in ("1", "2")}
        try:
            res, calls = call(state, "default", prompts.critic(parts, state.get("review"), grading), True, "S1.critic")
            c = res.data if isinstance(res.data, dict) else {}
            for no in ("1", "2"):                                     # 인용 줄 번호를 코드와 대조: 없는 줄은 지운다
                q = c.get("q" + no) or {}
                n_lines = len((r[no].get("code") or "").split("\n"))
                bad = [x for x in q.get("cited_lines", []) if not (isinstance(x, int) and 1 <= x <= n_lines)]
                q["cited_lines"] = [x for x in q.get("cited_lines", []) if x not in bad]
                if bad:
                    q["removed_lines"] = bad
                c["q" + no] = q
            c["weakness_tags"] = [t for t in (c.get("weakness_tags") or []) if t in prompts.WEAK][:3]
            c["label"] = "문서 근거 없음"
            return {"critic": c, "docs": [], "llm_calls": calls, "fallback_flags": ["critic", "no_company_context"],
                    "steps": _step("S1.critic", "done", res.provider)}
        except AuthError:
            raise
        except Exception as e:  # noqa
            return {"critic": {"error": str(e)[:300], "label": "문서 근거 없음"}, "docs": [],
                    "fallback_flags": ["critic_failed", "no_company_context"], "steps": _step("S1.critic", "fail", str(e))}

    def choose_type(state: State, doc_types: list[str]) -> tuple[str, str]:
        """등급 허용표 안에서, 1·2번에서 본 유형은 빼고, 문서 태그와 약점 인접 유형이 겹치는 것을 우선"""
        allowed = PR.ALLOWED[state["level"]]
        seen = {PR.get(state["res12"][no]["pid"])["type"] for no in ("1", "2")}
        tags = list((state.get("review") or {}).get("summary", {}).get("weakness_tags") or []) + list((state.get("critic") or {}).get("weakness_tags") or [])
        near = [t for w in tags for t in prompts.WEAK_TYPES.get(w, [])]
        cands = [t for t in allowed if t not in seen]
        for pool, why in ((set(doc_types) & set(near), "문서 유형 ∩ 약점 인접 유형"), (set(doc_types), "검색 문서의 유형"), (set(near), "약점 인접 유형")):
            pick = [t for t in cands if t in pool]
            if pick:
                return pick[0], why + f" ({', '.join(PR.TYPE_NAMES[t] for t in pick)})"
        t = random.Random(state["application_id"]).choice(cands or allowed)
        return t, "허용표에서 선택 (문서·약점 단서 없음)"

    def generate(state: State) -> dict:
        attempt = (state.get("gen_attempts") or 0) + 1
        top = (state.get("retrieval") or {}).get("top") or []
        doc_types = [t for x in top if x["id"] in (state.get("docs") or []) for t in x.get("types") or []]
        t, why = (state["q3_type"], state["type_reason"]) if state.get("q3_type") else choose_type(state, doc_types)
        up = {"q3_type": t, "type_reason": why, "gen_attempts": attempt}
        docs, related_ids, rflags = [], [], []
        try:
            with connect() as conn:
                for x in top:
                    if x["id"] in (state.get("docs") or []) and x["kind"] == "unit":
                        p = RT.unit_payload(conn, x["id"])
                        if p:
                            docs.append(p)
                if docs:                                              # 출제 입력 B안: Top 3 단위 코드의 related → tier 3 문서
                    sec_docs, related_ids, rflags = RT.related_docs(conn, settings, embedder,
                                                                    state["retrieval"].get("_related") or {},
                                                                    (state["retrieval"].get("query") or {}).get("bm25", ""), state.get("job"))
                    docs += sec_docs
            critic_path = bool((state.get("critic_check") or {}).get("run"))
            res, calls = call(state, "complex", prompts.generate(PR.TIER[state["level"]], PR.TYPE_NAMES.get(t, t), docs,
                                                                 state.get("gen_feedback") or "", critic_path), True, "S1.generate")
            return {**up, "spec": res.data, "llm_calls": calls, "related_doc_ids": related_ids,
                    "steps": _step("S1.generate", "done", f"{attempt}회차 · {res.provider}")}
        except AuthError:
            raise
        except Exception as e:  # noqa
            return {**up, "spec": None, "gen_feedback": f"출제 호출 실패: {str(e)[:200]}", "steps": _step("S1.generate", "fail", str(e))}

    def assign_q3(conn: psycopg.Connection, state: State, pid: str, version: int, reason: str) -> None:
        sid = exam.session_id(conn, app_id(state))
        conn.execute("""INSERT INTO coding_attempt (session_id, slot, problem_id, version, assigned_reason)
                        VALUES (%s,3,%s,%s,%s) ON CONFLICT (session_id, slot) DO NOTHING""", (sid, pid, version, reason))

    def cross_verify(state: State) -> dict:
        spec, fb = state.get("spec"), None
        if spec:
            try:
                v = VF.verify(spec)
                pid = f"llm-{state['application_id']}"
                q3 = {"id": pid, "slot": 3, "level": state["level"], "mode": "stdin", "type": state["q3_type"],
                      "origin": "AI 즉석 출제 (정돌테크 문서 검색 결과 반영)" if state.get("docs") else "AI 즉석 출제 (회사 맥락 없음)",
                      "title": str(spec["title"]), "statement": str(spec["statement"]), "input": str(spec["input"]), "output": str(spec["output"]),
                      "samples": v["samples"], "limit_ms": v["limit_ms"], "_cases": v["cases"], "ref_python": spec["solution"],
                      "ref_python2": spec["solution2"], "brute": spec["brute"], "gen": spec["generator"], "validator": spec["validator"],
                      "wrongs_code": spec["wrongs"], "verify": v["verify"], "source_doc_ids": state.get("related_doc_ids") or []}
                q3 = D20.mark_live_validated(q3)                      # 문제 표에 validated로 넣은 뒤에 배정 (DB ATTEMPT_NOT_APPROVED)
                with connect() as conn:
                    rows = rows_for(q3)
                    rows["coding_problem"]["status"] = "validated"
                    save_problem(conn, rows, approve=True)            # 같은 판본이 있으면 건드리지 않음
                    assign_q3(conn, state, pid, rows["coding_problem"]["version"], state["type_reason"])
                return {"q3": {"source": "llm", "pid": pid}, "verify_ok": True,
                        "steps": _step("S1.cross_verify", "done", f"{state['gen_attempts']}회차 통과")}
            except AuthError:
                raise
            except Exception as e:  # noqa
                fb = str(e)[:400]
        else:
            fb = state.get("gen_feedback") or "출제 실패"
        err = [{"attempt": state.get("gen_attempts") or 0, "error": fb[:600]}]
        if (state.get("gen_attempts") or 0) < max_gen:                   # 에디터 수정 1회 뒤 재검증
            return {"verify_ok": False, "gen_feedback": fb, "verify_errors": err, "steps": _step("S1.cross_verify", "fail", fb)}
        pid = PR.POOL[state["level"]]                                    # 2회 실패 → 같은 등급 대체 문제
        with connect() as conn:
            assign_q3(conn, state, pid, D20.PROBLEM_VERSION, state["type_reason"])
        return {"q3": {"source": "fallback", "pid": pid}, "verify_ok": True, "verify_errors": err,
                "fallback_flags": ["llm_verify_failed"], "steps": _step("S1.cross_verify", "done", f"{max_gen}회 실패 → 대체 문제 {pid}")}

    def route_after_verify(state: State) -> str:
        return "S1.wait_ct_end" if state.get("verify_ok") else "S1.generate"

    def wait_ct_end(state: State) -> dict:
        v = interrupt({"wait": "ct3", "phase": PHASE_CT, "application_id": state["application_id"], "q3": state["q3"]})
        try:
            Ct3Done.model_validate(v)
        except ValidationError:
            return {"event_flags": [f"wait_ct_end:ignored_event(phase={v.get('phase') if isinstance(v, dict) else None})"]}
        with connect() as conn:
            return {"q3_result": exam.slot_result(conn, app_id(state), 3)}

    def after_wait_ct_end(state: State) -> str:
        return "S1.finalize" if state.get("q3_result") else "S1.wait_ct_end"

    def finalize(state: State) -> dict:
        r3 = state["q3_result"]
        p3 = r3.get("partial", 0) if not r3.get("skipped") else 0
        lv = state["level"]
        q3score = round(R.START_SCORE[lv] + R.Q3_SPAN * p3 / 100, 1)
        with connect() as conn:
            a3 = exam.attempt_of(conn, app_id(state), 3)
        P3 = {"title": parse_title(a3["statement"]), "type": a3["type"]}
        rev3, calls = None, []
        if not r3.get("skipped"):
            try:
                res, calls = call(state, "default", prompts.review_q3(R.code_part(3, P3, r3)), True, "S1.finalize")
                rev3 = res.data
            except AuthError:
                raise
            except Exception as e:  # noqa
                rev3 = {"error": str(e)[:300]}
        s12 = (state.get("review") or {}).get("summary") or {}
        tags = list(dict.fromkeys((s12.get("weakness_tags") or []) + ((rev3 or {}).get("summary", {}) or {}).get("weakness_tags", [])
                                  + ((state.get("critic") or {}).get("weakness_tags") or [])))[:5]
        band, band_how = R.BAND[lv], "rule"                              # 판정 LLM 실패 시 규칙 밴드 (코딩 TRD 2장)
        try:
            res, c2 = call(state, "quick", prompts_band(lv, state, p3, tags), True, "S1.finalize")
            b = res.data.get("band") if isinstance(res.data, dict) else None
            if b in ("상", "중", "하"):
                band, band_how = b, "llm"
            calls = calls + c2
        except AuthError:
            raise
        except Exception:  # noqa
            pass
        final = {"q3score": q3score, "level": lv, "tier_label": PR.TIER[lv], "band": band, "band_how": band_how, "q3_partial": p3,
                 "weakness_summary": {"algorithms": s12.get("algorithms") or [], "weakness_tags": tags,
                                      "failed_groups": s12.get("failed_groups") or "", "strengths": s12.get("strengths") or []},
                 "review_q3": rev3, "prompt_version": prompts.PROMPT_VERSION, "finished": time.time()}
        allcalls = (state.get("llm_calls") or []) + calls
        save_result(connect, settings, state, final, allcalls)
        return {"final": final, "llm_calls": calls, "steps": _step("S1.finalize", "done", f"3번 환산 {q3score}")}

    g = StateGraph(State)
    for name, fn in (("wait_ct2", wait_ct2), ("S1.grade", grade), ("S1.review_12", review_12), ("S1.hyde", hyde), ("S1.retrieve", retrieve),
                     ("S1.critic", critic), ("S1.generate", generate), ("S1.cross_verify", cross_verify),
                     ("S1.wait_ct_end", wait_ct_end), ("S1.finalize", finalize)):
        g.add_node(name, fn)
    g.add_edge(START, "wait_ct2")
    g.add_conditional_edges("wait_ct2", after_wait_ct2, ["S1.grade", "wait_ct2"])
    if agent_llm is not None and AG.agent_on(settings):         # AGENT_LEAD_S1: grade 뒤 3번 준비를 출제 에이전트가 이끈다(바깥 순서·wait_ct_end·finalize는 그대로)
        A = AG.Agent(settings, {"review_12": review_12, "hyde": hyde, "retrieve": retrieve, "critic": critic, "generate": generate,
                                "cross_verify": cross_verify}, agent_llm)
        g.add_node("a_init", A.a_init)
        g.add_node("interviewer", A.interviewer)
        g.add_node("tools", A.tool_node)
        g.add_node("a_rule", A.a_rule)
        g.add_edge("S1.grade", "a_init")
        g.add_edge("a_init", "interviewer")
        g.add_conditional_edges("interviewer", A.route_interviewer, ["tools", "interviewer", "a_rule"])
        g.add_conditional_edges("tools", A.route_tools, ["S1.wait_ct_end", "interviewer"])
        g.add_edge("a_rule", "S1.wait_ct_end")
    else:
        g.add_edge("S1.grade", "S1.review_12")
        g.add_edge("S1.review_12", "S1.hyde")
        g.add_edge("S1.hyde", "S1.retrieve")
        g.add_conditional_edges("S1.retrieve", route_after_retrieve, ["S1.generate", "S1.critic"])
        g.add_edge("S1.critic", "S1.generate")
        g.add_edge("S1.generate", "S1.cross_verify")
        g.add_conditional_edges("S1.cross_verify", route_after_verify, ["S1.wait_ct_end", "S1.generate"])
    g.add_conditional_edges("S1.wait_ct_end", after_wait_ct_end, ["S1.finalize", "S1.wait_ct_end"])
    g.add_edge("S1.finalize", END)
    return g.compile(checkpointer=checkpointer)


def parse_title(statement: str) -> str:
    first = statement.split("\n", 1)[0]
    return first[2:] if first.startswith("# ") else first


def prompts_band(level: str, state: State, p3: float, tags: list) -> str:
    """화상 면접 난이도(상·중·하) 판정 입력: 등급·1·2·3번 부분 점수·품질 수준·약점. 코드 원문은 넣지 않는다."""
    q = (state.get("review") or {})
    levels = {k: ((q.get(k) or {}).get("skill") or {}).get("level") for k in ("q1", "q2")}
    return ("코딩 테스트 결과로 화상 면접 기술 질문의 난이도(상·중·하)를 하나 고른다. 점수·등급을 지원자에게 말하는 글이 아니라 면접 시작 난이도 참고다.\n"
            f"3번 등급: {PR.TIER[level]}, 1번 부분 점수 {state['res12']['1']['partial']}, 2번 {state['res12']['2']['partial']}, 3번 {p3}.\n"
            f"리뷰 품질 수준: {json.dumps(levels, ensure_ascii=False)}, 약점: {json.dumps(tags, ensure_ascii=False)}.\n"
            '출력은 JSON 객체 하나만: {"band":"상|중|하","reason":"한 문장"}')


def save_result(connect: Callable[[], psycopg.Connection], settings: Settings, state: State, final: dict, calls: list) -> None:
    """coding_review(문항별) · coding_result(응시 단위)를 한 트랜잭션으로 같은 키에 덮어쓴다. 상태(applications.status)는 바꾸지 않는다."""
    app = int(state["application_id"])
    prep = [c for c in calls if c.get("step") != "S1.finalize"]
    rev, rev3 = state.get("review") or {}, final.get("review_q3")
    cc, rt = state.get("critic_check") or {}, state.get("retrieval") or {}
    top3 = [{"id": x["id"], "kind": x["kind"], "types": x["types"], "dense_rank": x["dense_rank"], "bm25_rank": x["bm25_rank"], "rrf": x["rrf"]}
            for x in (rt.get("candidates") or [])[:settings.get("coding.top_k")]]
    with connect() as conn, conn.transaction():
        sid = exam.session_id(conn, app)
        for slot, q, status, summ in ((1, rev.get("q1"), None, rev.get("summary")), (2, rev.get("q2"), None, rev.get("summary")),
                                      (3, (rev3 or {}).get("q3") if isinstance(rev3, dict) else None,
                                       "q3_error" if isinstance(rev3, dict) and rev3.get("error") else ("done" if rev3 else None),
                                       (rev3 or {}).get("summary") if isinstance(rev3, dict) else None)):
            if not q and not status:
                continue
            a = exam.attempt_of(conn, app, slot)
            q = q or {}
            rubric = {k: q[k] for k in ("readability", "complexity", "edge", "idiom") if q.get(k)}
            conn.execute("""INSERT INTO coding_review (attempt_id, rubric_opinions, summary, quality_eval, explain_opinion, q3_status, prompt_version)
                            VALUES (%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (attempt_id) DO UPDATE SET rubric_opinions=EXCLUDED.rubric_opinions, summary=EXCLUDED.summary,
                              quality_eval=EXCLUDED.quality_eval, explain_opinion=EXCLUDED.explain_opinion, q3_status=EXCLUDED.q3_status,
                              prompt_version=EXCLUDED.prompt_version""",
                         (a["attempt_id"], json.dumps(rubric, ensure_ascii=False), json.dumps(summ, ensure_ascii=False) if summ else None,
                          json.dumps(q.get("skill"), ensure_ascii=False) if q.get("skill") else None, q.get("explain"), status,
                          prompts.PROMPT_VERSION))
        vals = {
            "session_id": sid, "q1_partial": state["res12"]["1"]["partial"], "q2_partial": state["res12"]["2"]["partial"],
            "q3_base_grade": state["base_level"], "q3_grade": state["level"],
            "upgrade_reason": json.dumps(state.get("boost"), ensure_ascii=False) if state.get("boost") else None,
            "q3_partial": final["q3_partial"], "q3_scaled": final["q3score"], "score_table_version": D20.SCORE_TABLE_VERSION,
            "fallback_flags": sorted(set(state.get("fallback_flags") or [])), "related_doc_ids": state.get("related_doc_ids") or [],
            "s1_llm_calls": len(prep), "hyde_variant": "D2", "critic_ran": cc.get("run"), "critic_reason": cc.get("reason"),
            "critic_overlap_types": cc.get("overlap"), "critic_wrong_types": cc.get("wrong_types"),
            "unit_code_gap_types": cc.get("needs_unit_types"),
            "critic_compare": json.dumps({"used": cc.get("rule"), "combos": cc.get("combos")}, ensure_ascii=False) if cc else None,
            "no_doc_evidence": bool(cc.get("run")),
            "weakness_summary": json.dumps(final["weakness_summary"], ensure_ascii=False), "interview_band": final["band"],
            "s1_trace": json.dumps({"hyde": state.get("hyde"), "query": rt.get("query"), "top3": top3, "q3_type": state.get("q3_type"),
                                    "type_reason": state.get("type_reason"), "gen_attempts": state.get("gen_attempts"),
                                    "verify_errors": state.get("verify_errors"), "llm_calls": calls, "steps": state.get("steps"),
                                    "band_how": final.get("band_how"), "review_summary": rev.get("summary"),
                                    **({"agent": AG.summary(state)} if state.get("ag") else {})}, ensure_ascii=False)}
        cols = list(vals)
        conn.execute(f"""INSERT INTO coding_result ({', '.join(cols)}) VALUES ({', '.join('%s' for _ in cols)})
                         ON CONFLICT (session_id) DO UPDATE SET {', '.join(f'{c}=EXCLUDED.{c}' for c in cols if c != 'session_id')}""",
                     list(vals.values()))
        conn.execute("UPDATE coding_session SET ended_at=now() WHERE session_id=%s AND ended_at IS NULL", (sid,))


def run_config(settings: Settings, application_id: int | str) -> dict:
    cfg = thread_config(f"S1-{application_id}")
    cfg["recursion_limit"] = settings.get("coding.agent.recursion_limit") if AG.agent_on(settings) else settings.get("coding.recursion_limit")
    return cfg


def start(graph, settings: Settings, application_id: int, job: str | None):
    init: State = {"graph_version": AG.graph_version(settings), "application_id": str(application_id), "job": job,
                   "event_flags": [], "fallback_flags": [], "llm_calls": [], "steps": [], "verify_errors": []}
    return graph.invoke(init, run_config(settings, application_id))


def resume(graph, settings: Settings, application_id: int, value: dict):
    cfg = run_config(settings, application_id)
    saved = graph.get_state(cfg).values.get("graph_version")
    if saved != AG.graph_version(settings):
        raise GraphVersionMismatch(f"저장된 graph_version={saved!r} ≠ 코드 {AG.graph_version(settings)!r}")
    return graph.invoke(Command(resume=value), cfg)
