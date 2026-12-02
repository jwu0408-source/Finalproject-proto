"""S3 지원자별 서브그래프: load → checks → judge(+verify) → report (S3 TRD v0.2 2장). 화상 면접이 끝나면 앞 단계 기록만 읽어 AI 평가 보고서를 만든다.

규칙 (CLAUDE.md §1): LLM이 글을 쓰는 곳은 judge뿐, 나머지는 코드. 상태 변경(interview → report_ready)은 report 노드 한 곳에서 보고서 저장과 같은 트랜잭션으로.
State는 키만 갖고(application_id·report_id·flags) 내용은 노드가 RDB에서 다시 읽는다. graph_version을 State에 두고 재개 때 검사한다. recursion_limit은 설정(final.recursion_limit).
LLM 실패는 멈추지 않고 보고서 '지연'(status delayed)으로 간다. 401·403만 멈춘다. 이 그래프에는 ⏸(사람 판단)가 없다 — 최종 선발(hr_decide)은 공고 단위 그래프(s3/posting.py).
"""
from __future__ import annotations

import operator
from typing import Annotated, Callable, TypedDict

import psycopg
from langgraph.graph import END, START, StateGraph

from interview_app.config import Settings
from interview_app.graph.checkpoint import thread_config
from interview_app.llm.router import LLMRouter
from interview_app.s3 import judge as J
from interview_app.s3.checks import run_checks
from interview_app.s3.load import load
from interview_app.s3.report import save_report


class State(TypedDict, total=False):
    graph_version: str
    application_id: str
    phase: str
    report_id: str | None
    report_status: str | None
    conclusion: str | None
    flags: Annotated[list, operator.add]


class GraphVersionMismatch(RuntimeError):
    pass


def _tier12_bodies(conn: psycopg.Connection, session_id: int) -> list[str]:
    """이 면접 근거 중 tier 1·2 청크 본문 (judge 프롬프트에 들어가면 안 되는 글: 입력 조립 assert용)."""
    return [r[0] for r in conn.execute(
        """SELECT v.chunk_text FROM interview_evidence e JOIN interview_session s USING (session_id)
           JOIN chunk_versions v ON v.corpus_version = s.corpus_version AND v.chunk_id = e.chunk_id
           WHERE e.session_id=%s AND v.tier IN (1,2)""", (session_id,))]


def build_s3_graph(settings: Settings, *, connect: Callable[[], psycopg.Connection], router: LLMRouter, checkpointer=None):
    version = settings.get("final.graph_version")

    def app_id(st: State) -> int:
        return int(st["application_id"])

    def n_load(st: State) -> dict:
        with connect() as conn:
            inp = load(conn, app_id(st))
        return {"phase": "S3", "flags": list(inp.flags)}

    def n_checks(st: State) -> dict:
        return {}                                                   # checks는 judge 입력과 보고서에 함께 쓰이므로 report 노드가 다시 계산(순수 코드)

    def n_judge_and_report(st: State) -> dict:
        with connect() as conn:
            inp = load(conn, app_id(st))
            checks = run_checks(inp, settings)
            consent = conn.execute("SELECT consent_api FROM interview_session WHERE session_id=%s", (inp.session_id,)).fetchone()[0]
            algo = {r[0] for r in conn.execute("SELECT key FROM algo_type")}
            bodies = _tier12_bodies(conn, inp.session_id)
        ji = J.build_input(inp, settings, checks, algo, bodies)
        outcome = J.run_judge(router, settings, ji, consent_overseas=consent)
        prov = router.external if consent else router.onprem
        with connect() as conn:
            rid = save_report(conn, inp, checks, outcome, ji, prov.name, prov.model)
        return {"report_id": str(rid), "report_status": outcome.status, "conclusion": outcome.conclusion,
                "flags": [f"judge:{f}" for f in outcome.flags]}

    g = StateGraph(State)
    g.add_node("load", n_load)
    g.add_node("checks", n_checks)
    g.add_node("judge_report", n_judge_and_report)
    g.add_edge(START, "load")
    g.add_edge("load", "checks")
    g.add_edge("checks", "judge_report")
    g.add_edge("judge_report", END)
    return g.compile(checkpointer=checkpointer)


def run_config(settings: Settings, application_id: int | str) -> dict:
    cfg = thread_config(f"S3-{application_id}")
    cfg["recursion_limit"] = settings.get("final.recursion_limit")
    return cfg


def run(graph, settings: Settings, application_id: int):
    """S3는 ⏸가 없어 한 번에 끝난다. 같은 지원 건을 다시 돌려도 보고서는 하나(저장은 같은 키)."""
    init: State = {"graph_version": settings.get("final.graph_version"), "application_id": str(application_id), "flags": []}
    return graph_invoke(graph, init, run_config(settings, application_id))


def graph_invoke(graph, init, cfg):
    return graph.invoke(init, cfg)
