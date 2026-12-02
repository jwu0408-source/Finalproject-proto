"""구글 가입·로그인 (DB 0040). 구글 서버는 부르지 않고 코드→정보 교환 자리에 가짜를 넣는다. S0_TEST_URL 필요."""
import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from interview_app.config import load_settings
from interview_app.llm.providers import FakeProvider
from interview_app.llm.router import LLMRouter
from interview_app.runtime import Runtime
from interview_app.web import accounts as AC
from interview_app.web import google_auth as G
from interview_app.web.applicant import create_applicant_app
from conftest import needs_db
from test_s3_posting import posting  # noqa: F401

pytestmark = needs_db
S = load_settings()
PW = "Passw0rd!"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def rt(s0_db_url, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="anthropic", model="x", is_onprem=False), onprem=FakeProvider(f, name="ollama", model="x", is_onprem=True))
    with Runtime(S, s0_db_url, router) as r:
        yield r


@pytest.fixture
def client(rt):
    with TestClient(create_applicant_app(rt)) as c:
        yield c


def uniq():
    return time.time_ns()


def begin(client, mode="login", nxt="#/"):
    r = client.get("/api/auth/google/start", params={"mode": mode, "next": nxt}, follow_redirects=False)
    assert r.status_code == 303, r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    return r, q["state"][0], q["nonce"][0]


def finish(client, rt, state, nonce, *, code="abc", sub=None, email=None, over=None):
    claims = {"aud": "test-client", "iss": "https://accounts.google.com", "exp": time.time() + 600, "nonce": nonce, "email_verified": True,
              "sub": sub, "email": email, "name": "구글 사용자", **(over or {})}
    rt.google = lambda c, verifier, s: claims
    return client.get("/api/auth/google/callback", params={"code": code, "state": state}, follow_redirects=False)


def accounts_with(rt, email):
    with rt.connect() as c:
        return c.execute("SELECT account_id, password_hash, phone FROM applicant_accounts WHERE lower(email)=lower(%s)", (email,)).fetchall()


def test_google_is_off_without_client_id_and_secret(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET")
    assert client.get("/api/account/me").json()["google_enabled"] is False
    r = client.get("/api/auth/google/start", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#/login?err=GOOGLE_DISABLED")


def test_start_sends_state_pkce_nonce_and_a_short_lived_httponly_cookie(client):
    assert client.get("/api/account/me").json()["google_enabled"] is True
    r, state, nonce = begin(client, nxt="#/apply/JP-X")
    u = urlparse(r.headers["location"]); q = parse_qs(u.query)
    assert f"{u.scheme}://{u.netloc}{u.path}" == S.get("google_auth.authorize_url")
    assert q["client_id"] == ["test-client"] and q["response_type"] == ["code"] and q["code_challenge_method"] == ["S256"] and q["code_challenge"][0]
    assert q["scope"] == [" ".join(S.get("google_auth.scopes"))] and q["redirect_uri"] == [S.get("google_auth.redirect_uri")] and len(state) >= 20 and len(nonce) >= 20
    ck = r.headers["set-cookie"].lower()
    assert "g_oauth=" in ck and "httponly" in ck and "samesite=lax" in ck and f"max-age={S.get('google_auth.state_ttl_s')}" in ck
    assert "client_secret" not in r.headers["location"]                                                   # 비밀은 주소에 없다
    assert client.get("/api/auth/google/start", params={"mode": "evil"}, follow_redirects=False).headers["location"].endswith("err=BAD_MODE")
    assert client.get("/api/auth/google/start", params={"mode": "link"}, follow_redirects=False).headers["location"].endswith("err=LOGIN_REQUIRED")   # 연결은 로그인한 사람만


def test_google_signup_creates_a_passwordless_account_that_needs_a_phone_before_applying(client, rt, posting):  # noqa: F811
    sub, em = f"sub{uniq()}", f"g{uniq()}@example.com"
    _, state, nonce = begin(client, nxt="#/apply/" + posting)
    r = finish(client, rt, state, nonce, sub=sub, email=em)
    assert r.status_code == 303 and "/#/phone?next=" in r.headers["location"]                           # 새 계정 → 휴대폰 입력 화면으로
    assert "ap_session=" in r.headers["set-cookie"].lower()
    (acc, pw_hash, phone), = accounts_with(rt, em)
    assert pw_hash is None and phone is None
    me = client.get("/api/account/me").json()
    assert me["logged_in"] and me["needs_phone"] is True and me["has_password"] is False and me["google_linked"] is True
    with rt.connect() as c:
        assert c.execute("SELECT provider, provider_subject FROM applicant_social_identities WHERE account_id=%s", (acc,)).fetchall() == [("google", sub)]
        cols = [x[0] for x in c.execute("SELECT column_name FROM information_schema.columns WHERE table_name='applicant_social_identities'").fetchall()]
    assert set(cols) == {"account_id", "provider", "provider_subject", "created_at"}                      # 토큰·프로필은 저장하지 않는다
    form = json.loads((ROOT / "db_lab" / "fixtures" / "T01_kim.json").read_text(encoding="utf-8"))
    blocked = client.post("/api/apply/form", json={"posting_code": posting, "form": form})
    assert blocked.status_code == 403 and blocked.json()["error"] == "PHONE_REQUIRED"                   # 휴대폰 입력 전에는 지원할 수 없다
    assert TestClient(client.app).post("/api/account/login", json={"email": em, "password": PW}).status_code == 401   # 비밀번호 로그인은 안 된다
    assert client.patch("/api/account/me", json={"name": "구글 사용자", "phone": "010-1234-5678"}).status_code == 200
    assert client.get("/api/account/me").json()["needs_phone"] is False
    # 같은 구글 계정으로 다시 들어오면 새로 만들지 않고 로그인한다(휴대폰이 있으니 돌아갈 곳으로)
    other = TestClient(client.app)
    _, s2, n2 = begin(other, nxt="#/")
    r2 = finish(other, rt, s2, n2, sub=sub, email=em)
    assert r2.status_code == 303 and r2.headers["location"].endswith("/#/") and len(accounts_with(rt, em)) == 1
    assert other.get("/api/account/me").json()["email"] == em
    assert other.post("/api/account/password", json={"old": PW, "new": "Newpassw0rd!"}).status_code in (401, 400)   # 구글 전용 계정은 바꿀 비밀번호가 없다


def test_callback_rejects_bad_state_missing_cookie_expired_attempt_and_denied(client, rt, monkeypatch):
    sub, em = f"sub{uniq()}", f"g{uniq()}@example.com"
    _, state, nonce = begin(client)
    r = finish(client, rt, "WRONG-" + state, nonce, sub=sub, email=em)
    assert r.headers["location"].endswith("err=GOOGLE_STATE") and accounts_with(rt, em) == []           # state 불일치
    fresh = TestClient(client.app)                                                                       # 쿠키 없는 브라우저(남이 만든 링크)
    assert finish(fresh, rt, state, nonce, sub=sub, email=em).headers["location"].endswith("err=GOOGLE_STATE")
    _, s3, n3 = begin(client)
    real = time.time
    monkeypatch.setattr("interview_app.web.google_auth.time.time", lambda: real() + S.get("google_auth.state_ttl_s") + 5)   # 시간이 지난 시도
    assert finish(client, rt, s3, n3, sub=sub, email=em).headers["location"].endswith("err=GOOGLE_STATE")
    monkeypatch.setattr("interview_app.web.google_auth.time.time", real)
    _, s4, _ = begin(client)
    d = client.get("/api/auth/google/callback", params={"error": "access_denied", "state": s4}, follow_redirects=False)
    assert d.headers["location"].endswith("err=GOOGLE_DENIED") and accounts_with(rt, em) == []


@pytest.mark.parametrize("over", [{"aud": "someone-else"}, {"iss": "https://evil.example"}, {"exp": 1}, {"nonce": "other"}, {"email_verified": False}, {"sub": ""}])
def test_unverified_or_mismatched_id_token_claims_create_nothing(client, rt, over):
    sub, em = f"sub{uniq()}", f"g{uniq()}@example.com"
    _, state, nonce = begin(client)
    r = finish(client, rt, state, nonce, sub=sub, email=em, over=over)
    assert r.headers["location"].endswith("err=GOOGLE_CLAIMS_INVALID") and accounts_with(rt, em) == []
    assert client.get("/api/account/me").json()["logged_in"] is False


def test_same_email_password_account_is_never_merged_automatically_but_can_be_linked_when_logged_in(client, rt):
    em, sub = f"g{uniq()}@example.com", f"sub{uniq()}"
    assert client.post("/api/account/signup", json={"email": em, "password": PW, "name": "김지원", "phone": "010-1234-5678", "agree": True}).status_code == 200
    _, state, nonce = begin(client)
    r = finish(client, rt, state, nonce, sub=sub, email=em)
    assert r.headers["location"].endswith("err=EMAIL_EXISTS")                                           # 자동 합치기 없음
    assert client.get("/api/account/me").json()["logged_in"] is False
    with rt.connect() as c:
        assert c.execute("SELECT count(*) FROM applicant_social_identities WHERE provider_subject=%s", (sub,)).fetchone()[0] == 0
    assert client.post("/api/account/login", json={"email": em, "password": PW}).status_code == 200      # 비밀번호로 로그인한 뒤 연결
    assert client.get("/api/account/me").json()["google_linked"] is False
    _, s2, n2 = begin(client, mode="link", nxt="#/me")
    r2 = finish(client, rt, s2, n2, sub=sub, email=em)
    assert r2.headers["location"].endswith("#/me?ok=GOOGLE_LINKED") and client.get("/api/account/me").json()["google_linked"] is True
    only = TestClient(client.app)                                                                        # 이제 구글만으로 같은 계정에 로그인
    _, s3, n3 = begin(only)
    assert finish(only, rt, s3, n3, sub=sub, email=em).status_code == 303
    assert only.get("/api/account/me").json()["email"] == em and len(accounts_with(rt, em)) == 1
    # 이미 연결된 구글을 다른 계정에 또 연결할 수 없다
    em2 = f"g{uniq()}@example.com"
    third = TestClient(client.app)
    assert third.post("/api/account/signup", json={"email": em2, "password": PW, "name": "두번째", "phone": "010-2222-3333", "agree": True}).status_code == 200
    assert third.post("/api/account/login", json={"email": em2, "password": PW}).status_code == 200
    _, s4, n4 = begin(third, mode="link", nxt="#/me")
    assert finish(third, rt, s4, n4, sub=sub, email=em).headers["location"].endswith("err=GOOGLE_ALREADY_LINKED")


def test_withdrawing_removes_the_google_link_so_the_same_google_account_can_join_again(client, rt):
    sub, em = f"sub{uniq()}", f"g{uniq()}@example.com"
    _, state, nonce = begin(client)
    finish(client, rt, state, nonce, sub=sub, email=em)
    assert client.patch("/api/account/me", json={"name": "구글 사용자", "phone": "010-1234-5678"}).status_code == 200
    assert client.delete("/api/account/me").status_code == 200
    assert accounts_with(rt, em) == []                                                                   # 탈퇴하면 이메일이 비워진다
    with rt.connect() as c:
        assert c.execute("SELECT count(*) FROM applicant_social_identities WHERE provider_subject=%s", (sub,)).fetchone()[0] == 0
    again = TestClient(client.app)
    _, s2, n2 = begin(again)
    assert finish(again, rt, s2, n2, sub=sub, email=em).status_code == 303 and len(accounts_with(rt, em)) == 1


def test_exchange_never_logs_or_returns_the_secret_and_failures_do_not_create_accounts(client, rt, monkeypatch):
    def boom(code, verifier, settings):
        raise RuntimeError("google down")
    rt.google = boom
    _, state, nonce = begin(client)
    r = client.get("/api/auth/google/callback", params={"code": "x", "state": state}, follow_redirects=False)
    assert r.headers["location"].endswith("err=GOOGLE_EXCHANGE_FAILED") and "test-secret" not in r.headers["location"]
    assert client.get("/api/account/me").json()["logged_in"] is False


def test_google_button_only_shows_in_client_code_and_secret_is_not_in_any_served_file():
    js = (ROOT / "interview_app" / "web" / "static" / "applicant" / "app.js").read_text(encoding="utf-8")
    assert "/api/auth/google/start" in js and "google_enabled" in js
    for p in (ROOT / "interview_app" / "web" / "static").rglob("*"):
        if p.is_file() and p.suffix in (".js", ".html", ".css"):
            assert "GOOGLE_CLIENT_SECRET" not in p.read_text(encoding="utf-8", errors="ignore")
