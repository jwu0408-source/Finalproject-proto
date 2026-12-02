"""담당관(관리자) 계정 (E-02, DB 0038). 회사 내부 아이디·비밀번호 — 로그인 이메일이 …@….com 형태면 로그인한다. 표준 라이브러리만 쓴다(scrypt, secrets).

- 지원자 계정(web/accounts.py)과 표·쿠키(`ad_session`)를 나눈다. 해시·비밀번호 규칙·토큰 해시 함수는 accounts의 것을 그대로 쓴다.
- 비밀번호는 scrypt 해시만, 세션 토큰은 sha256 해시만 저장한다. 로그인 실패 응답은 이메일 존재 여부를 가리지 않고, 실패가 많으면 잠시 잠근다.
- 2단계 인증·가입 신청·승인은 없다(회사 내부 계정이라는 계정주 결정). 계정은 `tools/staff_account.py` 로 만든다.
- 허용 도메인은 settings staff.allowed_domains(비어 있으면 …@….com 전체).
- 결정자 기록(decided_by·sent_by·closed_by …)에는 login_email 이 들어간다.
"""
from __future__ import annotations

import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import psycopg

from interview_app.config import Settings
from interview_app.redis_store import FailCounter
from interview_app.web import accounts as AC

COOKIE = "ad_session"
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.com$", re.IGNORECASE)
_fails: FailCounter | None = None                                        # 이메일별 최근 로그인 실패(Redis, 안 되면 프로세스 메모리)


def fails(settings: Settings) -> FailCounter:
    global _fails
    if _fails is None:
        _fails = FailCounter("staff", settings)
    return _fails


class StaffError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(code)
        self.code, self.message = code, message or code


def check_email(email: str, settings: Settings) -> str:
    """…@….com 형태이고(설정에 허용 도메인이 있으면 그 안에 있어야) 통과. 정규화한 이메일(앞뒤 공백 제거)을 돌려준다."""
    email = (email or "").strip()
    if not EMAIL.match(email):
        raise StaffError("EMAIL_FORMAT", "회사 이메일(…@….com) 형식으로 입력해 주세요")
    allowed = [d.lower().lstrip("@") for d in (settings.get("staff.allowed_domains") or [])]
    if allowed and email.rsplit("@", 1)[1].lower() not in allowed:
        raise StaffError("EMAIL_DOMAIN", "허용된 회사 도메인이 아닙니다")
    return email


def create_account(conn: psycopg.Connection, settings: Settings, *, email: str, password: str, name: str) -> int:
    email = check_email(email, settings)
    if not (name or "").strip():
        raise StaffError("NAME_REQUIRED", "이름을 입력해 주세요")
    try:
        AC.check_password_rule(password, settings)
    except AC.AccountError as e:
        raise StaffError(e.code, e.message) from None
    try:
        with conn.transaction():
            return conn.execute("INSERT INTO staff_accounts (login_email, password_hash, display_name) VALUES (%s,%s,%s) RETURNING staff_id",
                                (email, AC.hash_password(password, settings), name.strip())).fetchone()[0]
    except psycopg.errors.UniqueViolation:
        raise StaffError("EMAIL_TAKEN", "이미 등록된 이메일입니다") from None


def set_password(conn: psycopg.Connection, settings: Settings, *, email: str, password: str) -> None:
    try:
        AC.check_password_rule(password, settings)
    except AC.AccountError as e:
        raise StaffError(e.code, e.message) from None
    with conn.transaction():
        n = conn.execute("UPDATE staff_accounts SET password_hash=%s WHERE lower(login_email)=lower(%s)", (AC.hash_password(password, settings), email.strip())).rowcount
        if n != 1:
            raise StaffError("NO_ACCOUNT", "계정을 찾을 수 없습니다")
        conn.execute("DELETE FROM staff_sessions WHERE staff_id = (SELECT staff_id FROM staff_accounts WHERE lower(login_email)=lower(%s))", (email.strip(),))   # 다른 기기 로그인은 끊는다


def set_active(conn: psycopg.Connection, *, email: str, active: bool) -> None:
    with conn.transaction():
        n = conn.execute("UPDATE staff_accounts SET active=%s WHERE lower(login_email)=lower(%s)", (active, email.strip())).rowcount
        if n != 1:
            raise StaffError("NO_ACCOUNT", "계정을 찾을 수 없습니다")
        if not active:
            conn.execute("DELETE FROM staff_sessions WHERE staff_id = (SELECT staff_id FROM staff_accounts WHERE lower(login_email)=lower(%s))", (email.strip(),))


def _locked(email: str, settings: Settings) -> bool:
    return fails(settings).count(email, settings.get("staff.login_fail_window_minutes") * 60) >= settings.get("staff.login_max_fails")


def login(conn: psycopg.Connection, settings: Settings, *, email: str, password: str) -> tuple[str, datetime]:
    """성공하면 (세션 토큰 원문, 만료). 실패 응답은 이메일 존재 여부·비활성 여부를 가리지 않는다."""
    email = (email or "").strip()
    if _locked(email, settings):
        raise StaffError("LOGIN_LOCKED", "로그인 시도가 너무 많습니다. 잠시 뒤에 다시 시도해 주세요")
    row = conn.execute("SELECT staff_id, password_hash, active FROM staff_accounts WHERE lower(login_email)=lower(%s)", (email,)).fetchone()
    if row is None or not row[2] or not AC.verify_password(password, row[1]):
        fails(settings).add(email, settings.get("staff.login_fail_window_minutes") * 60)
        raise StaffError("LOGIN_FAILED", "이메일 또는 비밀번호가 맞지 않습니다")
    fails(settings).reset(email)
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=settings.get("staff.session_hours"))
    with conn.transaction():
        conn.execute("DELETE FROM staff_sessions WHERE expires_at < now()")
        conn.execute("INSERT INTO staff_sessions (token_hash, staff_id, expires_at) VALUES (%s,%s,%s)", (AC._token_hash(token), row[0], expires))
        conn.execute("UPDATE staff_accounts SET last_login_at=now() WHERE staff_id=%s", (row[0],))
    return token, expires


def staff_for(conn: psycopg.Connection, token: str | None) -> dict | None:
    if not token:
        return None
    row = conn.execute("""SELECT a.staff_id, a.login_email, a.display_name FROM staff_sessions s JOIN staff_accounts a USING (staff_id)
                          WHERE s.token_hash=%s AND s.expires_at > now() AND a.active""", (AC._token_hash(token),)).fetchone()
    return dict(zip(("staff_id", "email", "name"), row)) if row else None


def logout(conn: psycopg.Connection, token: str | None) -> None:
    if token:
        with conn.transaction():
            conn.execute("DELETE FROM staff_sessions WHERE token_hash=%s", (AC._token_hash(token),))
