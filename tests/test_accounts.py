"""지원자 계정(E-01, DB 0034): 가입·로그인·내 정보·탈퇴, 해시만 저장, 로그인 실패 한도, 쿠키 속성. S0_TEST_URL 필요."""
import time

import pytest
from fastapi.testclient import TestClient

from interview_app.config import load_settings
from interview_app.llm.providers import FakeProvider
from interview_app.llm.router import LLMRouter
from interview_app.runtime import Runtime
from interview_app.web import accounts as AC
from interview_app.web.applicant import create_applicant_app
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
PW = "Passw0rd!"


@pytest.fixture
def rt(s0_db_url):
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="anthropic", model="x", is_onprem=False), onprem=FakeProvider(f, name="ollama", model="x", is_onprem=True))
    with Runtime(S, s0_db_url, router) as r:
        yield r


@pytest.fixture
def client(rt):
    with TestClient(create_applicant_app(rt)) as c:
        yield c


def email():
    return f"user{time.time_ns()}@example.com"


def signup(client, em=None, pw=PW, **kw):
    body = {"email": em or email(), "password": pw, "name": "김지원", "phone": "010-1234-5678", "agree": True, **kw}
    return client.post("/api/account/signup", json=body), body


def test_signup_validates_and_stores_only_a_password_hash(client, rt):
    r, body = signup(client)
    assert r.status_code == 200
    with rt.connect() as c:
        h = c.execute("SELECT password_hash FROM applicant_accounts WHERE lower(email)=lower(%s)", (body["email"],)).fetchone()[0]
    assert h.startswith("scrypt$") and PW not in h and AC.verify_password(PW, h) and not AC.verify_password("wrong", h)
    assert signup(client, em=body["email"].upper())[0].status_code == 409                     # 이메일은 대소문자 구분 없이 하나
    assert signup(client, em="no-at-sign")[0].json()["error"] == "EMAIL_FORMAT"
    assert signup(client, pw="short1!")[0].json()["error"] == "PASSWORD_RULE"                # 최소 길이
    assert signup(client, pw="onlyletters!!")[0].json()["error"] == "PASSWORD_RULE"           # 숫자 없음
    assert signup(client, phone="01012345678")[0].json()["error"] == "PHONE_FORMAT"          # 3-4-4 하이픈 형식
    assert signup(client, name="  ")[0].json()["error"] == "NAME_REQUIRED"
    assert signup(client, agree=False)[0].json()["error"] == "AGREE_REQUIRED"


def test_login_cookie_session_logout_and_token_is_stored_hashed(client, rt):
    r, body = signup(client)
    assert client.get("/api/account/me").json()["logged_in"] is False
    r = client.post("/api/account/login", json={"email": body["email"], "password": PW})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "ap_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    token = client.cookies.get(AC.COOKIE)
    with rt.connect() as c:
        rows = c.execute("SELECT token_hash FROM applicant_sessions").fetchall()
    assert token and token not in [x[0] for x in rows] and AC._token_hash(token) in [x[0] for x in rows]    # 원문은 DB에 없다
    me = client.get("/api/account/me").json()
    assert me["logged_in"] and me["email"] == body["email"] and me["in_progress"] == 0
    assert client.post("/api/account/logout").status_code == 200
    assert client.get("/api/account/me").json()["logged_in"] is False
    client.cookies.set(AC.COOKIE, token)                                                    # 로그아웃한 토큰은 더 못 쓴다
    assert client.get("/api/account/me").json()["logged_in"] is False


def test_wrong_credentials_look_the_same_and_repeated_failures_lock_the_login(client):
    r, body = signup(client)
    bad = client.post("/api/account/login", json={"email": body["email"], "password": "Wrong123!"})
    ghost = client.post("/api/account/login", json={"email": email(), "password": "Wrong123!"})
    assert bad.status_code == ghost.status_code == 401 and bad.json() == ghost.json()      # 이메일 존재 여부를 알려 주지 않는다
    for _ in range(S.get("accounts.login_max_fails")):
        client.post("/api/account/login", json={"email": body["email"], "password": "Wrong123!"})
    locked = client.post("/api/account/login", json={"email": body["email"], "password": PW})
    assert locked.status_code == 429 and locked.json()["error"] == "LOGIN_LOCKED"          # 맞는 비밀번호도 잠시 막힌다
    AC._fails.clear()


def test_profile_password_change_drops_other_sessions_and_account_pages_need_login(client, rt):
    r, body = signup(client)
    assert client.get("/api/account/applications").status_code == 401 and client.patch("/api/account/me", json={"name": "a", "phone": "010-1111-2222"}).status_code == 401
    client.post("/api/account/login", json={"email": body["email"], "password": PW})
    assert client.patch("/api/account/me", json={"name": "박수정", "phone": "010-9999-8888"}).status_code == 200
    assert client.patch("/api/account/me", json={"name": "박수정", "phone": "bad"}).json()["error"] == "PHONE_FORMAT"
    assert client.get("/api/account/me").json()["name"] == "박수정"
    other = TestClient(client.app)                                                          # 다른 기기에서도 로그인
    other.post("/api/account/login", json={"email": body["email"], "password": PW})
    assert other.get("/api/account/me").json()["logged_in"]
    assert client.post("/api/account/password", json={"old": "Nope1234!", "new": "Newpass1!x"}).status_code == 401
    assert client.post("/api/account/password", json={"old": PW, "new": "weak"}).json()["error"] == "PASSWORD_RULE"
    assert client.post("/api/account/password", json={"old": PW, "new": "Newpass1!x"}).status_code == 200
    assert client.get("/api/account/me").json()["logged_in"]                                # 바꾼 기기는 유지
    assert other.get("/api/account/me").json()["logged_in"] is False                        # 다른 기기 로그인은 끊김
    assert client.get("/api/account/applications").json() == {"items": []}


def test_withdrawal_is_refused_with_an_active_application_and_frees_the_email_otherwise(client, rt, new_app):
    r, body = signup(client)
    client.post("/api/account/login", json={"email": body["email"], "password": PW})
    app = new_app("T01_kim")                                                                # 접수된(진행 중) 지원 건을 이 계정의 후보에 묶는다
    with rt.connect() as c:
        c.execute("UPDATE applicant_accounts SET candidate_id=(SELECT candidate_id FROM applications WHERE application_id=%s) WHERE lower(email)=lower(%s)", (app, body["email"]))
        c.commit()
    me = client.get("/api/account/me").json()
    assert me["in_progress"] == 1
    mine = client.get("/api/account/applications").json()["items"]
    assert len(mine) == 1 and set(mine[0]) == {"posting_code", "title", "status", "submitted_at", "application_id", "editable"} and mine[0]["status"] == "submitted"     # 점수·판정 칸 없음
    r = client.delete("/api/account/me")
    assert r.status_code == 409 and r.json()["error"] == "ACTIVE_APPLICATIONS"
    assert client.get("/api/account/me").json()["logged_in"]
    with rt.connect() as c:                                                                 # 진행 중 지원이 끝나면(종결 상태) 탈퇴할 수 있다
        c.execute("UPDATE applications SET status='withdrawn' WHERE application_id=%s", (app,))
        c.commit()
    assert client.delete("/api/account/me").status_code == 200
    assert client.get("/api/account/me").json()["logged_in"] is False
    assert client.post("/api/account/login", json={"email": body["email"], "password": PW}).status_code == 401      # 탈퇴한 계정은 로그인 불가
    with rt.connect() as c:
        assert c.execute("SELECT name, phone, withdrawn_at IS NOT NULL FROM applicant_accounts WHERE email LIKE 'withdrawn-%%@withdrawn.invalid' ORDER BY account_id DESC LIMIT 1").fetchone() == ("탈퇴한 지원자", "-", True)
    assert signup(client, em=body["email"])[0].status_code == 200                           # 이메일을 풀어 다시 가입 가능


def test_apply_without_login_is_refused_when_apply_requires_login_is_true(rt, monkeypatch):
    """settings accounts.apply_requires_login = true 이면 로그인 없는 지원은 파일을 읽기 전에 401 LOGIN_REQUIRED 로 거부하고, 로그인하면 문턱을 통과한다.
    (지금 기본값은 false — 6단계(한 명 끝까지) 전에 true로 전환, spec/90 OPEN-G4)"""
    class Required:
        def get(self, k):
            return True if k == "accounts.apply_requires_login" else S.get(k)

    monkeypatch.setattr(rt, "settings", Required())
    code = f"JP-TL{time.time_ns() % 10**9}"
    cols = "job_family, title, career_level, min_relevant_months, max_relevant_months, required_langs, topic, hrq_doc, headcount"
    with rt.connect() as c:
        c.execute(f"INSERT INTO job_postings (posting_code, {cols}, status) SELECT %s, {cols}, 'open' FROM job_postings WHERE posting_code='JP-BE-01'", (code,))
        c.commit()
    try:
        with TestClient(create_applicant_app(rt)) as client:
            assert client.get("/api/account/me").json()["apply_requires_login"] is True
            files = {"file": ("a.pdf", b"not a pdf", "application/pdf")}
            r = client.post("/api/apply", data={"posting_code": code}, files=files)
            assert r.status_code == 401 and r.json()["error"] == "LOGIN_REQUIRED", r.text                    # 로그인 없는 지원 거부
            with rt.connect() as c:
                assert c.execute("SELECT count(*) FROM applications WHERE posting_code=%s", (code,)).fetchone()[0] == 0
            em = email()
            assert client.post("/api/account/signup", json={"email": em, "password": PW, "name": "김지원", "phone": "010-1234-5678", "agree": True}).status_code == 200
            assert client.post("/api/account/login", json={"email": em, "password": PW}).status_code == 200
            r = client.post("/api/apply", data={"posting_code": code}, files=files)
            assert r.status_code == 422 and r.json()["error"] == "EXTRACT_NOT_PDF", r.text                   # 로그인하면 문턱을 지나 PDF 검사까지 간다
    finally:
        with rt.connect() as c:
            c.execute("DELETE FROM job_postings WHERE posting_code=%s", (code,))
            c.commit()
