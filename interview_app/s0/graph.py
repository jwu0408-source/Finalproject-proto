"""S0 서브그래프: qualify → retrieve → score → ⏸ hr_screen → save_decision → (합격) handoff.
(wait_invite · wait_access 는 링크 토큰 전달 방식을 정한 뒤 붙인다. invite.py에 DB 쪽은 있음)

규칙 (CLAUDE.md §1)
- 흐름은 코드 고정. LLM은 score에서 글만 쓴다. 상태 변경은 save_decision 한 곳.
- hr_screen은 interrupt만 한다(부작용 없음). 재개 값은 pydantic + phase 검사, 틀리면 무시하고 flags에 기록.
- thread_id = application_id. PostgresSaver만. graph_version을 State에 두고 재개 때 검사. State 칸은 추가만.
- recursion_limit은 설정에서 읽어 명시한다.
"""
from __future__ import annotations

import operator
from typing import Annotated, Callable, TypedDict

import psycopg
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import ValidationError

from interview_app.config import Settings
from interview_app.graph.checkpoint import thread_config
from interview_app.llm.router import LLMRouter
from interview_app.s0.decide import expire_hold, save_decision
from interview_app.s0.handoff import handoff_node
from interview_app.s0.lab.qualify import run as run_hard_filter
from interview_app.s0.lab.retrieve import retrieve_for
from interview_app.s0.schemas import PHASE_HR1, HoldExpired, HrDecision
from interview_app.s0.score import score_node


class S0State(TypedDict, total=False):
    graph_version: str
    application_id: str            # = thread_id
    phase: str
    consent_overseas: bool         # 국외 전송 동의(필수). 라우팅은 tier 기준
    screening_id: str | None
    note: str | None               # 하드 필터 비고. 경로를 바꾸지 않음
    decision_id: str | None
    handoff_id: str | None         # 화상 1·2번 입력 (= handoff 표의 키 application_id)
    hr_value: dict | None          # 마지막으로 받은 재개 값(검증 전)
    hr_outcome: str | None         # pass | reject | hold | None(무시됨)
    flags: Annotated[list[str], operator.add]


class GraphVersionMismatch(RuntimeError):
    pass


def build_s0_graph(settings: Settings, *, connect: Callable[[], psycopg.Connection], router: LLMRouter, checkpointer,
                   reranker=None, embedder=None):
    version = settings.get("screening.graph_version")

    def qualify(state: S0State) -> dict:
        app = int(state["application_id"])
        with connect() as conn:
            rows = run_hard_filter(conn, app)
        shown = [n for r in rows for n in r["notes"].values() if n]
        return {"note": " / ".join(shown) or None, "phase": "S0"}

    def retrieve(state: S0State) -> dict:
        with connect() as conn:
            hits = retrieve_for(conn, int(state["application_id"]), reranker)   # 재정렬은 점수만(순위는 RRF 그대로)
        notes = sorted({n for rows in hits.values() for r in rows for n in r["notes"]})
        return {"flags": [f"retrieve:{n}" for n in notes]}

    def score(state: S0State) -> dict:
        with connect() as conn:
            res = score_node(conn, router, int(state["application_id"]),
                             consent_overseas=state.get("consent_overseas", True))
        extra = [] if res["status"] == "passed" else [f"score:{res['status']}"]     # failed = 자동 정리 실패(결론 빈칸)
        return {"screening_id": res["screening_id"], "flags": extra + [f"score:{f}" for f in res["flags"]]}

    def hr_screen(state: S0State) -> dict:
        """⏸ 담당관 1차 결정 대기. 부작용 없음(화면은 RDB 뷰 v_screening_display를 읽는다)."""
        value = interrupt({"phase": PHASE_HR1, "application_id": state["application_id"],
                           "evaluation_id": state.get("screening_id")})
        return {"hr_value": value, "phase": "HR1"}

    def save(state: S0State) -> dict:
        raw = state.get("hr_value") or {}
        app = int(state["application_id"])
        parsed: HrDecision | HoldExpired | None = None
        for model in (HrDecision, HoldExpired):
            try:
                parsed = model.model_validate(raw)
                break
            except ValidationError:
                continue
        if parsed is None:                                   # 다른 단계 사건·틀린 형식: 무시하고 기록
            phase = raw.get("phase") if isinstance(raw, dict) else None
            return {"hr_outcome": None, "flags": [f"hr_screen:ignored_resume(phase={phase})"]}
        with connect() as conn:
            res = expire_hold(conn, app) if isinstance(parsed, HoldExpired) else save_decision(conn, app, parsed)
        if res.flag:                                         # DB 트리거 오류 코드를 그대로 기록
            return {"hr_outcome": None, "flags": [f"save_decision:{res.flag}"]}
        outcome = "reject" if isinstance(parsed, HoldExpired) else parsed.decision
        return {"hr_outcome": outcome, "decision_id": str(res.decision_id)}

    def handoff(state: S0State) -> dict:
        """합격자만. 실패해도 그래프는 멈추지 않고 '결핍 가치 없음'으로 저장한다(401·403만 멈춤)."""
        with connect() as conn:
            res = handoff_node(conn, router, embedder, int(state["application_id"]),
                               consent_overseas=state.get("consent_overseas", True))
        return {"handoff_id": state["application_id"], "flags": [f"handoff:{f}" for f in res["flags"]]}

    def after_save(state: S0State) -> str:                   # 분기는 조건부 엣지, 모델 호출 없음
        return {"pass": "handoff", "reject": END}.get(state.get("hr_outcome"), "hr_screen")

    g = StateGraph(S0State)
    for name, fn in (("qualify", qualify), ("retrieve", retrieve), ("score", score),
                     ("hr_screen", hr_screen), ("save_decision", save), ("handoff", handoff)):
        g.add_node(name, fn)
    g.add_edge(START, "qualify")
    g.add_edge("qualify", "retrieve")
    g.add_edge("retrieve", "score")
    g.add_edge("score", "hr_screen")
    g.add_edge("hr_screen", "save_decision")
    g.add_conditional_edges("save_decision", after_save, {"handoff": "handoff", END: END, "hr_screen": "hr_screen"})
    g.add_edge("handoff", END)
    return g.compile(checkpointer=checkpointer)


def run_config(settings: Settings, application_id: int | str) -> dict:
    cfg = thread_config(str(application_id))
    cfg["recursion_limit"] = settings.get("screening.recursion_limit")
    return cfg


def start(graph, settings: Settings, application_id: int, *, consent_overseas: bool, posting_id: str | None = None):
    init: S0State = {"graph_version": settings.get("screening.graph_version"), "application_id": str(application_id),
                     "consent_overseas": consent_overseas, "flags": []}
    return graph.invoke(init, run_config(settings, application_id))


def resume(graph, settings: Settings, application_id: int, value: dict):
    """재개 전에 체크포인트의 graph_version을 검사한다(다르면 멈춤)."""
    cfg = run_config(settings, application_id)
    saved = graph.get_state(cfg).values.get("graph_version")
    if saved != settings.get("screening.graph_version"):
        raise GraphVersionMismatch(f"저장된 graph_version={saved!r} ≠ 코드 {settings.get('screening.graph_version')!r}")
    return graph.invoke(Command(resume=value), cfg)
