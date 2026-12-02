"""PostgresSaver 연결 확인 (0단계). CHECKPOINT_TEST_URL(psycopg 형식)이 있을 때만 돈다.
- 체크포인트 표 생성
- thread_id = application_id 로 저장·재개
- interrupt 후 같은 thread_id 로 resume 하면 값이 이어진다
"""
import os
import uuid
from typing import TypedDict

import pytest

URL = os.environ.get("CHECKPOINT_TEST_URL")
pytestmark = pytest.mark.skipif(not URL, reason="CHECKPOINT_TEST_URL 없음")


class St(TypedDict, total=False):
    q: str
    answer: str


def build(saver):
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    def ask(state: St) -> St:
        return {"answer": interrupt({"question": "합격?"})}   # interrupt 노드에는 부수효과 없음

    g = StateGraph(St)
    g.add_node("ask", ask)
    g.add_edge(START, "ask")
    g.add_edge("ask", END)
    return g.compile(checkpointer=saver)


def test_interrupt_and_resume_on_postgres_saver():
    from langgraph.types import Command

    from interview_app.graph.checkpoint import open_checkpointer, thread_config

    cfg = thread_config(f"APP-{uuid.uuid4()}")
    with open_checkpointer(URL) as saver:
        graph = build(saver)
        graph.invoke({"q": "x"}, cfg)
        assert graph.get_state(cfg).next == ("ask",)
    with open_checkpointer(URL) as saver:        # 연결을 닫았다 다시 열어도 이어진다
        graph = build(saver)
        out = graph.invoke(Command(resume="pass"), cfg)
        assert out["answer"] == "pass"


def test_missing_url_stops_instead_of_memory_fallback(monkeypatch):
    from interview_app.graph.checkpoint import open_checkpointer

    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        with open_checkpointer(None):
            pass
