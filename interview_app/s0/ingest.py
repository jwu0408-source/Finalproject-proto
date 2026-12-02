"""S0 ingest · split_store (10_architecture §3 노드 1·2).

ingest      : 정제 JSON 검증(V1·V3~V5). 막히는 것(reject)이 있으면 저장하지 않고 오류 목록을 돌려준다.
split_store : 통과한 JSON을 RDB에 저장(정형·서술 원문)하고, 100자 이상 항목은 가려서 요약 → 벡터.
              요약 검증에 실패하면 그 항목만 원문 벡터로 대체(original_fallback), 지원 건 전체를 멈추지 않는다.
              저장은 한 트랜잭션: 실패하면 그 지원자는 아무것도 남지 않는다.
이 노드들은 LLM이 상태를 바꾸지 않는다. applications는 submitted로만 들어간다(DB 트리거).
"""
from __future__ import annotations

from datetime import date

import psycopg

from interview_app.config import Settings
from interview_app.s0.lab.load_resumes import load_one
from interview_app.s0.validate import Checked, validate


def ingest(conn: psycopg.Connection, settings: Settings, raw: dict, *, today: date | None = None) -> Checked:
    def posting_is_open(code: str) -> bool:
        row = conn.execute("SELECT NOT posting_closed(%s) FROM job_postings WHERE posting_code=%s", (code, code)).fetchone()
        return bool(row and row[0])

    def skill_is_registered(token: str) -> bool:
        return conn.execute("SELECT 1 FROM skill_aliases WHERE alias=lower(%s)", (token,)).fetchone() is not None

    return validate(raw, settings, today=today, posting_is_open=posting_is_open, skill_is_registered=skill_is_registered)


def split_store(conn: psycopg.Connection, checked: Checked, *, summarizer=None, embedder=None, replace: bool = False) -> dict:
    """반환: {application_id, report}. report에는 요약 실패·원문 대체·가린 곳(건수만) 목록이 있다."""
    if checked.blocked:
        raise ValueError("검증을 통과하지 못한 입력은 저장하지 않는다")
    report = load_one(conn, checked.data, replace, summarizer, embedder)
    row = conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                          WHERE c.candidate_code=%s AND a.posting_code=%s""",
                       (checked.data["candidate_code"], checked.data["posting_code"])).fetchone()
    return {"application_id": row[0], "report": report}
