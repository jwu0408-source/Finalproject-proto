"""지원자 계정 (E-01, DB 0034). 가입·로그인·내 정보·탈퇴. 표준 라이브러리만 쓴다(scrypt, secrets).

- 비밀번호는 scrypt 해시만 저장하고, 세션 토큰은 sha256 해시만 저장한다(토큰 원문은 쿠키에만, 로그·DB에 남기지 않는다).
- 쿠키 `ap_session`: HttpOnly · SameSite=Lax (https면 Secure). 관리자 사이트와는 다른 앱이라 쿠키가 섞이지 않는다.
- 계정은 후보(candidates)와 1:1로 묶는다(첫 지원 때 연결): 같은 사람이 같은 공고에 두 번 지원하면 기존 UNIQUE(candidate_id, posting_code)가 막고,
  다른 공고에는 지원할 수 있다(계정주 D1-A, 새 정책 없음).
- 탈퇴는 진행 중인 지원이 없을 때만 한다(철회 기준 OPEN-D4 확정 전: 진행 중 건의 철회는 문의로 회사가 처리). 탈퇴하면 이메일을 풀어 다시 가입할 수 있고, 계정 칸의 개인 값은 지운다.
- 값(비밀번호 최소 길이·세션 시간·로그인 실패 한도·scrypt 비용)은 settings accounts 한 곳.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import psycopg

from interview_app.config import Settings
from interview_app.redis_store import FailCounter

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE = re.compile(r"^\d{3}-\d{3,4}-\d{4}$")                                 # 휴대폰 3-4-4 (화면정의서 CAN-002)
TERMINAL = ("screen_failed", "screen_rejected", "final_pass", "final_fail", "no_show", "withdrawn")   # 종결 상태: 이 밖은 '진행 중'
COOKIE = "ap_session"


class AccountError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(code)
        self.code, self.message = code, message or code


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def hash_password(password: str, settings: Settings) -> str:
    c = settings.get("accounts.scrypt")
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=c["n"], r=c["r"], p=c["p"], dklen=32, maxmem=256 * 1024 * 1024)
    return f"scrypt${c['n']}${c['r']}${c['p']}${_b64(salt)}${_b64(h)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32, maxmem=256 * 1024 * 1024)
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def check_password_rule(password: str, settings: Settings) -> None:
    mn = settings.get("accounts.password_min_length")
    if len(password) < mn or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password) or not re.search(r"[^A-Za-z0-9]", password):
        raise AccountError("PASSWORD_RULE", f"비밀번호는 {mn}자 이상이며 영문·숫자·특수문자를 모두 포함해야 합니다")


def validate_profile(email: str | None, name: str, phone: str) -> None:
    if email is not None and not EMAIL.match(email.strip()):
        raise AccountError("EMAIL_FORMAT", "이메일 형식이 맞지 않습니다")
    if not name.strip():
        raise AccountError("NAME_REQUIRED", "이름을 입력해 주세요")
    if not PHONE.match(phone.strip()):
        raise AccountError("PHONE_FORMAT", "휴대폰 번호는 010-1234-5678 형식으로 입력해 주세요")


_fails: FailCounter | None = None                                             # 이메일별 최근 로그인 실패(Redis, 안 되면 프로세스 메모리) — redis_store.FailCounter


def fails(settings: Settings) -> FailCounter:
    global _fails
    if _fails is None:
        _fails = FailCounter("applicant", settings)
    return _fails


def _too_many_fails(email: str, settings: Settings) -> bool:
    return fails(settings).count(email, settings.get("accounts.login_fail_window_minutes") * 60) >= settings.get("accounts.login_max_fails")


def signup(conn: psycopg.Connection, settings: Settings, *, email: str, password: str, name: str, phone: str) -> int:
    validate_profile(email, name, phone)
    check_password_rule(password, settings)
    try:
        with conn.transaction():
            return conn.execute("""INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES (%s,%s,%s,%s) RETURNING account_id""",
                                (email.strip(), hash_password(password, settings), name.strip(), phone.strip())).fetchone()[0]
    except psycopg.errors.UniqueViolation:
        raise AccountError("EMAIL_TAKEN", "이미 가입된 이메일입니다") from None


def login(conn: psycopg.Connection, settings: Settings, *, email: str, password: str) -> tuple[str, datetime]:
    """성공하면 (세션 토큰 원문, 만료). 실패 응답은 이메일 존재 여부를 가리지 않는다."""
    if _too_many_fails(email, settings):
        raise AccountError("LOGIN_LOCKED", "로그인 시도가 너무 많습니다. 잠시 뒤에 다시 시도해 주세요")
    row = conn.execute("SELECT account_id, password_hash, withdrawn_at FROM applicant_accounts WHERE lower(email)=lower(%s)", (email.strip(),)).fetchone()
    if row is None or row[2] is not None or row[1] is None or not verify_password(password, row[1]):      # row[1] None = 구글 전용 계정(비밀번호 로그인 불가)
        fails(settings).add(email, settings.get("accounts.login_fail_window_minutes") * 60)
        raise AccountError("LOGIN_FAILED", "이메일 또는 비밀번호가 맞지 않습니다")
    fails(settings).reset(email)
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=settings.get("accounts.session_hours"))
    with conn.transaction():
        conn.execute("DELETE FROM applicant_sessions WHERE expires_at < now()")
        conn.execute("INSERT INTO applicant_sessions (token_hash, account_id, expires_at) VALUES (%s,%s,%s)", (_token_hash(token), row[0], expires))
    return token, expires


def account_for(conn: psycopg.Connection, token: str | None) -> dict | None:
    if not token:
        return None
    row = conn.execute("""SELECT a.account_id, a.email, a.name, a.phone, a.candidate_id FROM applicant_sessions s JOIN applicant_accounts a USING (account_id)
                          WHERE s.token_hash=%s AND s.expires_at > now() AND a.withdrawn_at IS NULL""", (_token_hash(token),)).fetchone()
    return dict(zip(("account_id", "email", "name", "phone", "candidate_id"), row)) if row else None


def logout(conn: psycopg.Connection, token: str | None) -> None:
    if token:
        with conn.transaction():
            conn.execute("DELETE FROM applicant_sessions WHERE token_hash=%s", (_token_hash(token),))


def update_profile(conn: psycopg.Connection, account_id: int, *, name: str, phone: str) -> None:
    validate_profile(None, name, phone)
    with conn.transaction():
        conn.execute("UPDATE applicant_accounts SET name=%s, phone=%s WHERE account_id=%s", (name.strip(), phone.strip(), account_id))


def change_password(conn: psycopg.Connection, settings: Settings, account_id: int, *, old: str, new: str, keep_token: str | None = None) -> None:
    row = conn.execute("SELECT password_hash FROM applicant_accounts WHERE account_id=%s", (account_id,)).fetchone()
    if row is None or row[0] is None or not verify_password(old, row[0]):                           # 구글 전용 계정은 바꿀 비밀번호가 없다
        raise AccountError("LOGIN_FAILED", "현재 비밀번호가 맞지 않습니다")
    check_password_rule(new, settings)
    with conn.transaction():
        conn.execute("UPDATE applicant_accounts SET password_hash=%s WHERE account_id=%s", (hash_password(new, settings), account_id))
        conn.execute("DELETE FROM applicant_sessions WHERE account_id=%s AND token_hash <> %s", (account_id, _token_hash(keep_token or "")))   # 다른 기기 로그인은 끊는다


def in_progress_count(conn: psycopg.Connection, candidate_id: int | None) -> int:
    if candidate_id is None:
        return 0
    return conn.execute("SELECT count(*) FROM applications WHERE candidate_id=%s AND NOT (status = ANY(%s))", (candidate_id, list(TERMINAL))).fetchone()[0]


def withdraw(conn: psycopg.Connection, account_id: int) -> None:
    """탈퇴. 진행 중인 지원이 있으면 거절한다(OPEN-D4 철회 기준 전). 이메일·이름·연락처는 지우고 세션은 모두 끊는다(후보·지원 기록은 보관 기한까지 그대로)."""
    row = conn.execute("SELECT candidate_id FROM applicant_accounts WHERE account_id=%s AND withdrawn_at IS NULL FOR UPDATE", (account_id,)).fetchone()
    if row is None:
        raise AccountError("NO_ACCOUNT", "계정을 찾을 수 없습니다")
    if in_progress_count(conn, row[0]):
        raise AccountError("ACTIVE_APPLICATIONS", "진행 중인 지원이 있어 탈퇴할 수 없습니다. 지원 철회가 필요하면 문의하기로 알려 주세요")
    with conn.transaction():
        conn.execute("DELETE FROM applicant_sessions WHERE account_id=%s", (account_id,))
        conn.execute("DELETE FROM applicant_social_identities WHERE account_id=%s", (account_id,))        # 같은 구글 계정으로 다시 가입할 수 있게 연결을 지운다
        conn.execute("""UPDATE applicant_accounts SET withdrawn_at=now(), email=%s, name='탈퇴한 지원자', phone='-', password_hash='withdrawn'
                        WHERE account_id=%s""", (f"withdrawn-{account_id}@withdrawn.invalid", account_id))


def my_applications(conn: psycopg.Connection, account_id: int) -> list[dict]:
    """내 지원 현황: 공고·상태·접수일과 지원서 수정 가능 여부(editable)만(점수·판정·AI 근거 없음)."""
    rows = conn.execute("""SELECT p.posting_code, p.title, a.status, a.submitted_at, a.application_id, resume_editable(a.application_id)
                           FROM applicant_accounts ac JOIN applications a ON a.candidate_id = ac.candidate_id
                           JOIN job_postings p USING (posting_code) WHERE ac.account_id=%s ORDER BY a.submitted_at DESC""", (account_id,)).fetchall()
    return [dict(zip(("posting_code", "title", "status", "submitted_at", "application_id", "editable"), r)) for r in rows]


def my_notices(conn: psycopg.Connection, account_id: int) -> list[dict]:
    """내 알림(합격 소식 등). 점수·판정 근거는 없다.
    ① 담당관이 보낸 안내(applicant_notice: 불합격·보류·미응시) ② 사람이 내린 합격 결정(1차·최종) — 합격은 안내 기록 표가 쌓지 않으므로 결정 기록에서 읽는다.
    nid는 알림 하나의 이름(n/s/f + 번호), ts는 시각(초). 읽음 표시는 브라우저가 ts로 기억한다."""
    rows = conn.execute("""SELECT 'n'||n.notice_id, a.application_id, p.title, n.kind, n.stage, n.sent_at
                             FROM applicant_accounts ac JOIN applications a ON a.candidate_id = ac.candidate_id
                             JOIN job_postings p USING (posting_code) JOIN applicant_notice n ON n.application_id = a.application_id
                            WHERE ac.account_id=%(a)s
                           UNION ALL
                           SELECT 's'||d.decision_id, a.application_id, p.title, 'pass', 'screening', d.decided_at
                             FROM applicant_accounts ac JOIN applications a ON a.candidate_id = ac.candidate_id
                             JOIN job_postings p USING (posting_code) JOIN v_latest_decision d ON d.application_id = a.application_id
                            WHERE ac.account_id=%(a)s AND d.decision='pass'
                           UNION ALL
                           SELECT 'f'||d.decision_id, a.application_id, p.title, 'pass', 'final', d.decided_at
                             FROM applicant_accounts ac JOIN applications a ON a.candidate_id = ac.candidate_id
                             JOIN job_postings p USING (posting_code) JOIN v_latest_final_decision d ON d.application_id = a.application_id
                            WHERE ac.account_id=%(a)s AND d.decision='pass' AND a.status='final_pass'
                           ORDER BY 6 DESC""", {"a": account_id}).fetchall()
    return [{"nid": r[0], "application_id": r[1], "title": r[2], "kind": r[3], "stage": r[4], "sent_at": r[5], "ts": r[5].timestamp()} for r in rows]


def candidate_code_for(conn: psycopg.Connection, account: dict) -> str | None:
    if account.get("candidate_id") is None:
        return None
    return conn.execute("SELECT candidate_code FROM candidates WHERE candidate_id=%s", (account["candidate_id"],)).fetchone()[0]


def link_candidate(conn: psycopg.Connection, account_id: int, candidate_code: str) -> None:
    """첫 지원이 끝난 뒤 계정에 후보를 묶는다(이미 묶였으면 그대로)."""
    with conn.transaction():
        conn.execute("""UPDATE applicant_accounts SET candidate_id = (SELECT candidate_id FROM candidates WHERE candidate_code=%s)
                        WHERE account_id=%s AND candidate_id IS NULL""", (candidate_code, account_id))
