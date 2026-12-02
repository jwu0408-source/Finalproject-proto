"""S3 공고 단위 thread (thread_id = posting_code): 순위 삽입 → 확정 패스 → ⏸ hr_decide → save_final_decision (S3 TRD v0.2 5.2·7.2, 10 §7).

흐름 (코드가 정한다): rank_next(대기 중인 recommend를 하나씩 이진 삽입) → finalize(공고 평가가 끝났고 대기가 없으면 확정 패스) →
공고가 마감·순위 확정이면 ⏸ hr_decide ↔ save_final_decision (지원자 한 명씩, 열린 보고서가 없을 때까지) → END.
준비가 안 되면(마감 전·응시 중) 그냥 END — 같은 thread에 다시 start()를 부르면(새 보고서·마감 알림) 이어서 한다.

규칙: interrupt 노드에는 부작용이 없다. 재개 값은 pydantic + phase·graph_version 검사(틀리면 무시하고 flags 기록). 상태 변경은 save_final_decision 한 곳.
LLM은 rank_agent뿐(외부 API, tier 0·3 + 가린 글). 한 번 돌 때 순위에 넣는 수는 final.rank.batch_max(코드 카운터), recursion_limit은 final.posting_recursion_limit.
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
from interview_app.s3 import rank as R
from interview_app.s3.decide import PHASE_S3, HoldExpiredResume, HrDecideResume, expire_final_hold, save_final_decision


class PostingState(TypedDict, total=False):
    graph_version: str
    posting_code: str                  # = thread_id
    phase: str
    ranked_now: int                    # 이번 호출에서 순위에 넣은 수 (batch_max 카운터)
    pending: int                       # 순위 대기 수
    ready: bool                        # 공고 마감 + 응시 중 없음 + 순위 확정
    open_reports: int                  # 아직 최종 결정이 없는(report_ready) 지원 건 수
    hr_value: dict | None
    hr_outcome: str | None             # pass | reject | hold | None(무시됨)
    flags: Annotated[list[str], operator.add]


class GraphVersionMismatch(RuntimeError):
    pass


def _ints(conn: psycopg.Connection, posting: str) -> tuple[bool, bool, int]:
    complete, final = conn.execute("SELECT posting_eval_complete(%s), posting_rank_final(%s)", (posting, posting)).fetchone()
    open_reports = conn.execute("SELECT count(*) FROM applications WHERE posting_code=%s AND status='report_ready'", (posting,)).fetchone()[0]
    return complete, final, open_reports


def build_posting_graph(settings: Settings, *, connect: Callable[[], psycopg.Connection], router: LLMRouter, checkpointer=None):
    version = settings.get("final.posting_graph_version")

    def conn_():
        c = connect()
        c.autocommit = True                          # 비교 기록이 LLM 호출 사이에 바로 남도록 (rank.py)
        return c

    def n_rank_next(st: PostingState) -> dict:
        posting = st["posting_code"]
        with conn_() as conn:
            todo = R.pending(conn, posting)
            if not todo:
                return {"pending": 0, "phase": PHASE_S3}
            out = R.insert_application(conn, router, settings, posting, todo[0])
            left = len(R.pending(conn, posting))
        return {"pending": left, "ranked_now": st.get("ranked_now", 0) + 1, "phase": PHASE_S3,
                "flags": [f"rank:{todo[0]}:{f}" for f in out["flags"]] + ([f"rank:{todo[0]}:{out['source']}"] if out["source"] == "score_fallback" else [])}

    def after_rank(st: PostingState) -> str:
        if st.get("pending", 0) > 0 and st.get("ranked_now", 0) < settings.get("final.rank.batch_max"):
            return "rank_next"
        return "finalize"

    def n_finalize(st: PostingState) -> dict:
        """공고 평가가 끝났고 대기가 없고 순위가 아직 확정이 아니면 확정 패스. 그 뒤 ready·open_reports를 계산한다."""
        posting = st["posting_code"]
        flags: list[str] = []
        with conn_() as conn:
            complete, final, _ = _ints(conn, posting)
            if complete and not final and st.get("pending", 0) == 0 and not R.pending(conn, posting):
                out = R.finalize(conn, router, settings, posting)
                flags += [f"finalize:{f}" for f in out["flags"]]
            complete, final, open_reports = _ints(conn, posting)
        return {"ready": bool(complete and final), "open_reports": open_reports, "flags": flags}

    def after_finalize(st: PostingState) -> str:
        return "hr_decide" if st.get("ready") and st.get("open_reports", 0) > 0 else END

    def n_hr_decide(st: PostingState) -> dict:
        """⏸ 담당관 최종 결정 대기. 부작용 없음(화면은 RDB 뷰 v_final_ranking·v_final_report_display를 읽는다)."""
        value = interrupt({"phase": PHASE_S3, "posting_code": st["posting_code"], "open_reports": st.get("open_reports", 0)})
        return {"hr_value": value, "phase": PHASE_S3}

    def n_save(st: PostingState) -> dict:
        raw = st.get("hr_value") or {}
        posting = st["posting_code"]
        parsed: HrDecideResume | HoldExpiredResume | None = None
        for model in (HrDecideResume, HoldExpiredResume):
            try:
                parsed = model.model_validate(raw)
                break
            except ValidationError:
                continue
        if parsed is None:
            phase = raw.get("phase") if isinstance(raw, dict) else None
            return {"hr_outcome": None, "flags": [f"hr_decide:ignored_resume(phase={phase})"]}
        if parsed.graph_version != version:
            return {"hr_outcome": None, "flags": [f"hr_decide:ignored_resume(graph_version={parsed.graph_version})"]}
        with conn_() as conn:
            res = (expire_final_hold(conn, posting, parsed.application_id) if isinstance(parsed, HoldExpiredResume)
                   else save_final_decision(conn, posting, parsed))
            _, _, open_reports = _ints(conn, posting)
        if res.flag:                                         # DB 트리거 오류 코드를 그대로 기록
            return {"hr_outcome": None, "open_reports": open_reports, "flags": [f"save_final_decision:{res.flag}"]}
        outcome = "reject" if isinstance(parsed, HoldExpiredResume) else parsed.decision
        return {"hr_outcome": outcome, "open_reports": open_reports}

    def after_save(st: PostingState) -> str:                 # 분기는 조건부 엣지, 모델 호출 없음
        return "hr_decide" if st.get("open_reports", 0) > 0 else END

    g = StateGraph(PostingState)
    for name, fn in (("rank_next", n_rank_next), ("finalize", n_finalize), ("hr_decide", n_hr_decide), ("save_final_decision", n_save)):
        g.add_node(name, fn)
    g.add_edge(START, "rank_next")
    g.add_conditional_edges("rank_next", after_rank, {"rank_next": "rank_next", "finalize": "finalize"})
    g.add_conditional_edges("finalize", after_finalize, {"hr_decide": "hr_decide", END: END})
    g.add_edge("hr_decide", "save_final_decision")
    g.add_conditional_edges("save_final_decision", after_save, {"hr_decide": "hr_decide", END: END})
    return g.compile(checkpointer=checkpointer)


def run_config(settings: Settings, posting_code: str) -> dict:
    cfg = thread_config(posting_code)
    cfg["recursion_limit"] = settings.get("final.posting_recursion_limit")
    return cfg


def waiting(graph, settings: Settings, posting_code: str) -> bool:
    """⏸ hr_decide에서 기다리는 중인가."""
    return bool(graph.get_state(run_config(settings, posting_code)).next)


def start(graph, settings: Settings, posting_code: str):
    """순위 대기를 처리하고, 마감·확정이면 ⏸까지 간다. 이미 ⏸에서 기다리는 중이면 아무것도 하지 않는다(재개 값만 받는다)."""
    if waiting(graph, settings, posting_code):
        return None
    init: PostingState = {"graph_version": settings.get("final.posting_graph_version"), "posting_code": posting_code,
                          "ranked_now": 0, "pending": 0, "flags": []}
    return graph.invoke(init, run_config(settings, posting_code))


def resume(graph, settings: Settings, posting_code: str, value: dict):
    """재개 전에 체크포인트의 graph_version을 검사한다(다르면 멈춤)."""
    cfg = run_config(settings, posting_code)
    saved = graph.get_state(cfg).values.get("graph_version")
    want = settings.get("final.posting_graph_version")
    if saved != want:
        raise GraphVersionMismatch(f"저장된 graph_version={saved!r} ≠ 코드 {want!r}")
    return graph.invoke(Command(resume=value), cfg)
