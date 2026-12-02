"""구글 가입·로그인 (CAN-002·003 간편 가입, DB 0040). OAuth 2.0 인가 코드 흐름 + PKCE.

- **저장하는 것**: 구글 사용자 고유 ID(sub)·연결 시각뿐. 액세스·리프레시 토큰, 프로필 사진은 저장하지 않는다. 계정은 이메일이 아니라 sub 로 찾는다(이메일은 바뀔 수 있음).
- **검증**: state(브라우저 쿠키와 대조) · PKCE(code_verifier) · nonce · id_token 의 iss·aud·exp·nonce·email_verified. id_token 은 구글 토큰 서버에서 TLS 로 직접 받은 것이라
  서명 검증은 생략해도 된다(구글 문서). `email_verified` 가 참인 메일만 받는다.
- **같은 이메일의 비밀번호 계정이 있으면 자동으로 합치지 않는다**(계정 탈취 방지): 그 계정에 로그인한 뒤 '구글 연결'로 묶는다.
- 구글 전용 계정은 비밀번호가 없다(비밀번호 로그인 불가). 휴대폰은 가입 직후 화면에서 받고, 입력 전에는 지원할 수 없다.
- 클라이언트 ID·비밀은 환경변수 GOOGLE_CLIENT_ID · GOOGLE_CLIENT_SECRET(.env). 둘 다 있어야 켜진다. 나머지 값은 settings google_auth.
- 시험은 `Exchanger` 자리에 가짜를 넣는다(구글 서버를 부르지 않음).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlencode

import psycopg

from interview_app.config import Settings
from interview_app.web import accounts as AC

STATE_COOKIE = "g_oauth"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


def client_id() -> str:
    return os.environ.get("GOOGLE_CLIENT_ID", "").strip()


def client_secret() -> str:
    return os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()


def enabled(settings: Settings) -> bool:
    return bool(settings.get("google_auth.enabled")) and bool(client_id()) and bool(client_secret())


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def start(settings: Settings, *, mode: str, nxt: str) -> tuple[str, str]:
    """인가 요청 주소와, 브라우저에 심을 쿠키 값(state·verifier·nonce·모드·돌아갈 곳·만든 시각)을 돌려준다."""
    if mode not in ("login", "link"):
        raise AC.AccountError("BAD_MODE", "잘못된 요청입니다")
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    q = {"client_id": client_id(), "redirect_uri": settings.get("google_auth.redirect_uri"), "response_type": "code",
         "scope": " ".join(settings.get("google_auth.scopes")), "state": state, "nonce": nonce,
         "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256", "prompt": "select_account"}
    cookie = json.dumps({"s": state, "n": nonce, "v": verifier, "m": mode, "x": nxt if nxt.startswith("#/") else "#/", "t": int(time.time())})
    return settings.get("google_auth.authorize_url") + "?" + urlencode(q), cookie


def read_cookie(raw: str | None, settings: Settings) -> dict | None:
    try:
        d = json.loads(raw or "")
    except ValueError:
        return None
    if not isinstance(d, dict) or not all(k in d for k in ("s", "n", "v", "m", "x", "t")):
        return None
    return d if time.time() - d["t"] <= settings.get("google_auth.state_ttl_s") else None            # 오래된 시도는 버린다


# 인가 코드 → 구글이 확인해 준 사용자 정보(sub·email·name). 시험에서는 가짜를 넣는다.
Exchanger = Callable[[str, str, Settings], dict]


def exchange(code: str, verifier: str, settings: Settings) -> dict:
    import httpx
    r = httpx.post(settings.get("google_auth.token_url"), timeout=settings.get("google_auth.http_timeout_s"),
                   data={"code": code, "client_id": client_id(), "client_secret": client_secret(), "redirect_uri": settings.get("google_auth.redirect_uri"),
                         "grant_type": "authorization_code", "code_verifier": verifier})
    if r.status_code != 200:
        raise AC.AccountError("GOOGLE_EXCHANGE_FAILED", "구글 인증을 마치지 못했습니다. 다시 시도해 주세요")
    idt = r.json().get("id_token", "")
    try:
        body = idt.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError):
        raise AC.AccountError("GOOGLE_EXCHANGE_FAILED", "구글 인증을 마치지 못했습니다. 다시 시도해 주세요") from None


def check_claims(claims: dict, nonce: str) -> dict:
    """aud·iss·exp·nonce·email_verified 를 확인하고 {sub, email, name} 만 남긴다."""
    ok = (claims.get("aud") == client_id() and claims.get("iss") in ISSUERS and float(claims.get("exp") or 0) > time.time()
          and claims.get("nonce") == nonce and claims.get("email_verified") in (True, "true") and claims.get("sub") and claims.get("email"))
    if not ok:
        raise AC.AccountError("GOOGLE_CLAIMS_INVALID", "구글 계정 확인에 실패했습니다. 메일이 인증된 구글 계정으로 다시 시도해 주세요")
    return {"sub": str(claims["sub"]), "email": str(claims["email"]).strip(), "name": (claims.get("name") or "").strip()}


def _session(conn: psycopg.Connection, settings: Settings, account_id: int) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=settings.get("accounts.session_hours"))
    with conn.transaction():
        conn.execute("DELETE FROM applicant_sessions WHERE expires_at < now()")
        conn.execute("INSERT INTO applicant_sessions (token_hash, account_id, expires_at) VALUES (%s,%s,%s)", (AC._token_hash(token), account_id, expires))
    return token, expires


def login_or_signup(conn: psycopg.Connection, settings: Settings, who: dict) -> tuple[str, datetime, bool]:
    """구글 사용자 → (세션 토큰, 만료, 새로 가입했는가). 연결된 계정이 있으면 로그인, 없으면 가입. 같은 이메일의 기존 계정이 있으면 EMAIL_EXISTS."""
    row = conn.execute("""SELECT a.account_id FROM applicant_social_identities i JOIN applicant_accounts a USING (account_id)
                          WHERE i.provider='google' AND i.provider_subject=%s AND a.withdrawn_at IS NULL""", (who["sub"],)).fetchone()
    if row:
        token, exp = _session(conn, settings, row[0])
        return token, exp, False
    if conn.execute("SELECT 1 FROM applicant_accounts WHERE lower(email)=lower(%s)", (who["email"],)).fetchone():
        raise AC.AccountError("EMAIL_EXISTS", "이미 같은 이메일로 가입한 계정이 있습니다. 그 계정으로 로그인한 뒤 내 정보에서 구글을 연결해 주세요")
    name = who["name"] or who["email"].split("@")[0]
    try:
        with conn.transaction():
            acc = conn.execute("INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES (%s, NULL, %s, NULL) RETURNING account_id", (who["email"], name)).fetchone()[0]
            conn.execute("INSERT INTO applicant_social_identities (account_id, provider, provider_subject) VALUES (%s,'google',%s)", (acc, who["sub"]))
    except psycopg.errors.UniqueViolation:
        raise AC.AccountError("EMAIL_EXISTS", "이미 같은 이메일로 가입한 계정이 있습니다. 그 계정으로 로그인한 뒤 내 정보에서 구글을 연결해 주세요") from None
    token, exp = _session(conn, settings, acc)
    return token, exp, True


def link(conn: psycopg.Connection, account_id: int, who: dict) -> None:
    """로그인한 내 계정에 구글을 연결한다. 이미 다른 계정에 묶인 구글이거나 내 계정에 이미 구글이 있으면 거절."""
    try:
        with conn.transaction():
            conn.execute("INSERT INTO applicant_social_identities (account_id, provider, provider_subject) VALUES (%s,'google',%s)", (account_id, who["sub"]))
    except psycopg.errors.UniqueViolation:
        raise AC.AccountError("GOOGLE_ALREADY_LINKED", "이 구글 계정은 이미 연결되어 있습니다(다른 계정이거나 이미 연결됨)") from None


def linked(conn: psycopg.Connection, account_id: int) -> bool:
    return conn.execute("SELECT 1 FROM applicant_social_identities WHERE account_id=%s AND provider='google'", (account_id,)).fetchone() is not None
