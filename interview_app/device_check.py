"""장치 점검 기록과 '글로 답하기'(E-06) 허용 판정 (PROPOSAL_0037, 계정주 11-13).

- 화상 직전 점검 결과를 기존 `device_check`(0026) 표에 기록한다(새 표·칸 없음). detail = {"camera": bool, "mic": bool, "identity": bool | null}.
  identity(본인 확인)는 아직 구현 전이라 null이면 통과로 본다. 점검은 링크당 최대 `hiring_policy.device_tries`회, 통과하면 더 기록하지 않는다.
- **글로 답하기 허용 = 점검을 한도만큼 모두 실패했고, 그 모든 시도에서 카메라는 통과·마이크만 실패.** 신청·승인은 없다(계정주 결정).
  카메라·본인 확인 실패는 지금 규칙 그대로(허용 안 됨). 서버가 이 기록으로 판정하고 화면이 보낸 값은 믿지 않는다.
- 점수·판정·순위와 무관하다.
"""
from __future__ import annotations

import json

import psycopg


class DeviceError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(code)
        self.code, self.message = code, message or code


def _invite_id(conn: psycopg.Connection, application_id: int) -> int:
    row = conn.execute("SELECT invite_id FROM coding_invite WHERE application_id=%s AND revoked_at IS NULL", (application_id,)).fetchone()
    if row is None:
        raise DeviceError("NO_INVITE", "응시 링크가 없습니다")
    return row[0]


def _limit(conn: psycopg.Connection) -> int:
    return conn.execute("SELECT device_tries FROM hiring_policy WHERE id=1").fetchone()[0]


def _rows(conn: psycopg.Connection, invite_id: int) -> list[tuple[bool, dict]]:
    return [(ok, d or {}) for ok, d in conn.execute("SELECT ok, detail FROM device_check WHERE invite_id=%s ORDER BY try_no", (invite_id,)).fetchall()]


def eligible(rows: list[tuple[bool, dict]], limit: int) -> bool:
    """글로 답하기 허용 조건. 순수 함수."""
    if len(rows) < limit or any(ok for ok, _ in rows):
        return False
    return all(d.get("camera") is True and d.get("mic") is False and d.get("identity") in (None, True) for _, d in rows)


def text_mode_allowed(conn: psycopg.Connection, application_id: int) -> bool:
    try:
        return eligible(_rows(conn, _invite_id(conn, application_id)), _limit(conn))
    except DeviceError:
        return False


def record_check(conn: psycopg.Connection, application_id: int, *, camera: bool, mic: bool, identity: bool | None = None) -> dict:
    """점검 한 번을 기록한다. 이미 통과했거나 한도에 이르면 기록하지 않고 현재 상태만 돌려준다."""
    iid, limit = _invite_id(conn, application_id), _limit(conn)
    with conn.transaction():
        conn.execute("SELECT 1 FROM coding_invite WHERE invite_id=%s FOR UPDATE", (iid,))      # 같은 링크의 동시 점검을 줄 세운다
        rows = _rows(conn, iid)
        recorded = False
        if not any(ok for ok, _ in rows) and len(rows) < limit:
            detail = {"camera": bool(camera), "mic": bool(mic), "identity": identity}
            ok = bool(camera and mic and identity is not False)
            conn.execute("INSERT INTO device_check (invite_id, try_no, ok, detail) VALUES (%s,%s,%s,%s)", (iid, len(rows) + 1, ok, json.dumps(detail)))
            rows.append((ok, detail))
            recorded = True
    passed = any(ok for ok, _ in rows)
    return {"recorded": recorded, "ok": passed, "tries": len(rows), "limit": limit, "locked": not passed and len(rows) >= limit, "text_mode": eligible(rows, limit)}
