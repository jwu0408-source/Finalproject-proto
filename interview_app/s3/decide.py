"""S3 ⏸ hr_decide 뒤의 저장 노드 (S3 TRD v0.2 7.2): save_final_decision · 보류 만료(system:hold_expired).

상태 변경(report_ready → final_pass·final_fail)은 이 파일 안에서만, 결정 기록과 같은 트랜잭션으로 한다. LLM 없음.
허용 조건은 DB 트리거가 강제한다(DECISION_WRONG_STATUS·DECISION_STALE_REPORT·POSTING_EVAL_INCOMPLETE·POSTING_RANK_NOT_FINAL·HOLD_NOT_EXPIRED …).
걸리면 오류 코드를 SaveResult.flag로 돌려준다(그래프를 멈추지 않음).
"""
from __future__ import annotations

from typing import Literal

import psycopg
from pydantic import BaseModel, field_validator

from interview_app.db import error_code
from interview_app.s0.schemas import SaveResult

PHASE_S3 = "S3"
STATUS_AFTER = {"pass": "final_pass", "reject": "final_fail"}          # hold = 상태 유지
HOLD_EXPIRED_BY = "system:hold_expired"
HOLD_EXPIRED_REASON = "보류 기간 경과"        # 기간(hold_days)은 DB 정책값


class HrDecideResume(BaseModel):
    """⏸ hr_decide 재개 값 (FastAPI 재개 엔드포인트 하나로만 들어온다). 판단은 사람이다 — 'system:' 결정자는 사람이 낼 수 없다."""
    phase: Literal["S3"]
    graph_version: str
    decision: Literal["pass", "reject", "hold"]
    decided_by: str
    reason: str
    report_id: str

    @field_validator("decided_by", "reason", "report_id")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("비어 있을 수 없습니다")
        return v

    @field_validator("decided_by")
    @classmethod
    def _human_only(cls, v: str) -> str:
        if v.lower().startswith("system:"):
            raise ValueError("system: 결정자는 시스템 노드만 쓴다 (DB 0031 guard_system_decision)")
        return v


class HoldExpiredResume(BaseModel):
    """⏸ hr_decide 재개 값 (예약 작업). 보류 기간이 지났을 때만 쓰며, 판정은 DB 트리거(HOLD_NOT_EXPIRED)가 한다."""
    phase: Literal["S3"]
    graph_version: str
    hold_expired: Literal[True]
    application_id: int


def _record_and_move(conn, application_id: int, decision: str, decided_by: str, reason: str, report_id: int | None) -> tuple[int, str]:
    sess = conn.execute("""SELECT r.interview_session_id, (SELECT session_id FROM coding_session c WHERE c.application_id = r.application_id)
                           FROM final_report r WHERE r.application_id=%s""", (application_id,)).fetchone()
    isess, csess = sess if sess else (None, None)
    with conn.transaction():
        did = conn.execute("""INSERT INTO final_decisions (application_id, decision, decided_by, reason, interview_session_id, coding_session_id, report_id)
                              VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING decision_id""",
                           (application_id, decision, decided_by, reason, isess, csess, report_id)).fetchone()[0]
        target = STATUS_AFTER.get(decision)
        if target:
            conn.execute("UPDATE applications SET status=%s WHERE application_id=%s", (target, application_id))
        status = conn.execute("SELECT status FROM applications WHERE application_id=%s", (application_id,)).fetchone()[0]
    return did, status


def save_final_decision(conn: psycopg.Connection, posting_code: str, d: HrDecideResume) -> SaveResult:
    """결정 기록 → 상태 변경을 한 트랜잭션으로. report_id가 이 공고 지원 건의 보고서가 아니면 거절(flag)."""
    try:
        rid = int(d.report_id)
    except ValueError:
        return SaveResult(decision_id=None, status=None, flag="DECISION_STALE_REPORT")
    row = conn.execute("""SELECT r.application_id FROM final_report r JOIN applications a USING (application_id)
                          WHERE r.report_id=%s AND a.posting_code=%s""", (rid, posting_code)).fetchone()
    if row is None:
        return SaveResult(decision_id=None, status=None, flag="DECISION_STALE_REPORT")
    try:
        did, status = _record_and_move(conn, row[0], d.decision, d.decided_by, d.reason, rid)
        return SaveResult(decision_id=did, status=status)
    except psycopg.errors.Error as e:
        return SaveResult(decision_id=None, status=None, flag=error_code(e))


def expire_final_hold(conn: psycopg.Connection, posting_code: str, application_id: int) -> SaveResult:
    """보류가 hold_days(hiring_policy)를 넘겼으면 system:hold_expired 불합격을 남기고 report_ready → final_fail. 기간 판정은 DB 트리거."""
    row = conn.execute("""SELECT r.report_id FROM final_report r JOIN applications a USING (application_id)
                          WHERE a.application_id=%s AND a.posting_code=%s""", (application_id, posting_code)).fetchone()
    if row is None:
        return SaveResult(decision_id=None, status=None, flag="DECISION_STALE_REPORT")
    try:
        did, status = _record_and_move(conn, application_id, "reject", HOLD_EXPIRED_BY, HOLD_EXPIRED_REASON, row[0])
        return SaveResult(decision_id=did, status=status)
    except psycopg.errors.Error as e:
        return SaveResult(decision_id=None, status=None, flag=error_code(e))


def expired_final_hold_ids(conn: psycopg.Connection, posting_code: str | None = None) -> list[int]:
    """예약 작업(5단계)이 읽는 목록: 최종 보류 만료 건."""
    q = """SELECT h.application_id FROM v_hold_expired h JOIN applications a USING (application_id)
           WHERE h.stage='final' AND (%s::text IS NULL OR a.posting_code=%s) ORDER BY h.application_id"""
    return [r[0] for r in conn.execute(q, (posting_code, posting_code))]
