"""S0 save_decision · 보류 만료 (10_architecture §3 노드 6-1).

상태 변경은 이 파일 안에서만, 결정 기록과 같은 트랜잭션으로 한다. LLM 출력은 상태를 바꾸지 않는다.
허용 전이·결정 조건은 DB 트리거가 강제하고, 걸리면 오류 코드를 SaveResult.flag로 돌려준다(그래프를 멈추지 않음).
"""
from __future__ import annotations

import psycopg

from interview_app.db import error_code
from interview_app.s0.schemas import HrDecision, SaveResult

STATUS_AFTER = {"pass": "screen_passed", "reject": "screen_rejected"}   # hold = 상태 유지
HOLD_EXPIRED_BY = "system:hold_expired"                                  # DB 0031이 허용하는 유일한 시스템 결정자
HOLD_EXPIRED_REASON = "보류 기간이 지나 자동 불합격 처리"


def _record_and_move(cur, application_id: int, decision: str, decided_by: str, reason: str,
                     evaluation_id: int | None) -> tuple[int, str]:
    cur.execute("""INSERT INTO screening_decisions (application_id, decision, decided_by, reason, evaluation_id)
                   VALUES (%s,%s,%s,%s,%s) RETURNING decision_id""",
                (application_id, decision, decided_by, reason, evaluation_id))
    decision_id = cur.fetchone()[0]
    target = STATUS_AFTER.get(decision)
    if target:
        cur.execute("UPDATE applications SET status=%s WHERE application_id=%s", (target, application_id))
    cur.execute("SELECT status FROM applications WHERE application_id=%s", (application_id,))
    return decision_id, cur.fetchone()[0]


def save_decision(conn: psycopg.Connection, application_id: int, d: HrDecision) -> SaveResult:
    """결정 기록 → 상태 변경을 한 트랜잭션으로. 실패하면 둘 다 남지 않고 flag만 돌려준다."""
    try:
        with conn.transaction(), conn.cursor() as cur:
            decision_id, status = _record_and_move(cur, application_id, d.decision, d.decided_by, d.reason,
                                                   d.evaluation_id)
        return SaveResult(decision_id=decision_id, status=status)
    except psycopg.errors.Error as e:
        return SaveResult(decision_id=None, status=None, flag=error_code(e))


def expire_hold(conn: psycopg.Connection, application_id: int) -> SaveResult:
    """보류가 hold_days(hiring_policy)를 넘겼으면 system:hold_expired 불합격을 기록하고 상태를 바꾼다.
    기간 판정은 DB 트리거(HOLD_NOT_EXPIRED)가 한다 — 아직이면 flag만 남고 아무것도 바뀌지 않는다."""
    try:
        with conn.transaction(), conn.cursor() as cur:
            decision_id, status = _record_and_move(cur, application_id, "reject", HOLD_EXPIRED_BY,
                                                   HOLD_EXPIRED_REASON, None)
        return SaveResult(decision_id=decision_id, status=status)
    except psycopg.errors.Error as e:
        return SaveResult(decision_id=None, status=None, flag=error_code(e))


def expired_hold_ids(conn: psycopg.Connection) -> list[int]:
    """처리 작업(5단계 스케줄러)이 읽는 목록: 1차 보류 만료 건."""
    with conn.cursor() as cur:
        cur.execute("SELECT application_id FROM v_hold_expired WHERE stage='screening' ORDER BY application_id")
        return [r[0] for r in cur.fetchall()]
