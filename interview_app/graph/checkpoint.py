"""체크포인트 연결. PostgresSaver만 쓴다 (Redis·SQLite 금지, CLAUDE.md §3).

thread_id 규칙: 지원 건 = application_id, 공고 = posting_code.
DATABASE_URL이 없거나 Postgres가 안 떠 있으면 여기서 멈춘다 (메모리 저장소로 조용히 대체하지 않음).
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

from langgraph.checkpoint.postgres import PostgresSaver


def thread_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


@contextmanager
def open_checkpointer(database_url: str | None = None) -> Iterator[PostgresSaver]:
    url = database_url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL이 없습니다 (.env). 체크포인트는 PostgresSaver만 쓸 수 있습니다.")
    with PostgresSaver.from_conn_string(url) as saver:
        saver.setup()          # 체크포인트 표 생성(이미 있으면 그대로)
        yield saver
