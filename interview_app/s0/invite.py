"""S0 wait_invite · wait_access (10_architecture §3 노드 7-1·7-2).

- 응시 안내는 담당관이 직접 보낸다(자동 발송·재발송 없음, DB 0031 coding_invite_once).
- 링크 토큰 원문은 저장·로그하지 않는다. DB에는 sha256 해시만 둔다.
- 만료 = 발송 + invite_days (DB 트리거가 계산·0030에서 마감일과 min).
- 접속(wait_access): 링크 사용 기록 · 코딩 세션 생성 · 상태 coding 을 한 트랜잭션으로. 응시 기간 전(not_yet)·마지막 시작 시각 뒤(too_late)·기한 지남은 링크를 사용 처리하지 않고 돌려보낸다(DB 0035 exam_start_state).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

import psycopg

from interview_app.db import error_code


class InviteError(Exception):
    """코드는 DB 오류 코드(INVITE_EXPIRED 등) 또는 INVITE_INVALID."""

    def __init__(self, code: str, info: dict | None = None):
        super().__init__(code)
        self.code = code
        self.info = info or {}                  # EXAM_NOT_YET: start_at, EXAM_TOO_LATE: last_start_at


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_invite(conn: psycopg.Connection, application_id: int, sent_by: str) -> str:
    """담당관 응시 안내 발송. 코딩 대기 → invite_sent. 토큰 원문은 반환값으로만 한 번 나간다."""
    token = secrets.token_urlsafe(32)
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("""INSERT INTO coding_invite (application_id, sent_by, expires_at, token_hash)
                           VALUES (%s,%s, now() + interval '1 day', %s)""",     # expires_at은 트리거가 다시 계산
                        (application_id, sent_by, hash_token(token)))
            cur.execute("UPDATE applications SET status='invite_sent' WHERE application_id=%s", (application_id,))
    except psycopg.errors.Error as e:
        raise InviteError(error_code(e)) from None
    return token


def start_with_token(conn: psycopg.Connection, token: str, graph_thread_id: str, graph_version: str) -> int:
    """지원자가 링크로 접속. 처음이면 코딩 세션을 만들고 coding 으로 바꾼다.
    이미 coding 이면(재접속) 같은 지원 건을 그대로 돌려준다(저장은 같은 키 덮어쓰기)."""
    digest = hash_token(token)
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("""SELECT i.invite_id, i.application_id, i.token_hash, i.used_at, i.revoked_at, a.status
                           FROM coding_invite i JOIN applications a USING (application_id)
                           WHERE i.token_hash = %s FOR UPDATE OF i""", (digest,))
            row = cur.fetchone()
            if row is None or not hmac.compare_digest(row[2], digest) or row[4] is not None:
                raise InviteError("INVITE_INVALID")
            invite_id, app_id, _, used_at, _, status = row
            if status == "coding" and used_at is not None:
                return app_id
            if status != "invite_sent":
                raise InviteError("INVITE_INVALID")
            # 시작 가능 여부(DB 0035 exam_start_state): not_yet(기간 시작 전)·too_late(마지막 시작 시각 뒤)는 링크를 사용 처리하지 않고 돌려보낸다
            cur.execute("""SELECT exam_start_state(%s), p.exam_from, exam_last_start_at(%s)
                           FROM applications a JOIN job_postings p USING (posting_code) WHERE a.application_id = %s""", (invite_id, invite_id, app_id))
            state, exam_from, last_start = cur.fetchone()
            if state == "not_yet":
                raise InviteError("EXAM_NOT_YET", {"start_at": exam_from})
            if state == "too_late":
                raise InviteError("EXAM_TOO_LATE", {"last_start_at": last_start})
            if state != "ok":
                raise InviteError("INVITE_EXPIRED")
            cur.execute("UPDATE coding_invite SET used_at=now() WHERE invite_id=%s", (invite_id,))
            cur.execute("""INSERT INTO coding_session (application_id, graph_thread_id, graph_version, started_at)
                           VALUES (%s,%s,%s, now())""", (app_id, graph_thread_id, graph_version))
            cur.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (app_id,))
            return app_id
    except psycopg.errors.Error as e:
        raise InviteError(error_code(e)) from None
