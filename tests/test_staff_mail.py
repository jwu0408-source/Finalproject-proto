"""담당관 로그인(E-02, DB 0038)과 알림 메일(E-12). S0_TEST_URL 필요. 로그인 시험은 개발용 헤더 로그인(STAFF_DEV_HEADER)을 끄고 돈다."""
import time

import pytest
from fastapi.testclient import TestClient

from interview_app import mailer as MAIL
from interview_app.config import load_settings
from interview_app.llm.providers import FakeProvider
from interview_app.llm.router import LLMRouter
from interview_app.runtime import Runtime
from interview_app.s0.decide import save_decision
from interview_app.s0.schemas import HrDecision
from interview_app.web import staff_auth as SA
from interview_app.web.admin import create_admin_app
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
PW = "Staff!2026x"


@pytest.fixture
def rt(s0_db_url):
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="anthropic", model="x", is_onprem=False), onprem=FakeProvider(f, name="ollama", model="x", is_onprem=True))
    with Runtime(S, s0_db_url, router) as r:
        yield r


@pytest.fixture
def adm(rt, monkeypatch):
    monkeypatch.delenv("STAFF_DEV_HEADER", raising=False)               # 운영과 같은 조건: 세션 쿠키만 통한다
    with TestClient(create_admin_app(rt, applicant_url="http://applicant.test")) as c:
        yield c


def email():
    return f"hr{time.time_ns()}@jeongdol.com"


def make(rt, em=None, pw=PW):
    em = em or email()
    with rt.connect() as c:
        SA.create_account(c, S, email=em, password=pw, name="담당관")
    return em


def login(adm, em, pw=PW):
    return adm.post("/api/auth/login", json={"email": em, "password": pw})


class FakeMailer:
    def __init__(self, status="sent", boom=None):
        self.backend, self.status, self.boom, self.sent = "smtp", status, boom, []

    def send(self, to, subject, body):
        if self.boom:
            raise MAIL.MailError(self.boom)
        self.sent.append((to, subject, body))
        return self.status


def test_email_must_look_like_a_company_com_address_and_domain_list_is_a_setting(rt):
    for bad in ("no-at", "a@b.org", "a@b", "a b@c.com", "@c.com", ""):
        with pytest.raises(SA.StaffError) as e:
            SA.check_email(bad, S)
        assert e.value.code == "EMAIL_FORMAT"
    assert SA.check_email("  Kim@Jeongdol.COM ", S) == "Kim@Jeongdol.COM"                          # …@….com 형태면 통과(허용 도메인 목록이 비어 있을 때)

    class Cfg:
        def get(self, k):
            return ["jeongdol.com"] if k == "staff.allowed_domains" else S.get(k)
    assert SA.check_email("a@jeongdol.com", Cfg()) == "a@jeongdol.com"
    with pytest.raises(SA.StaffError) as e:
        SA.check_email("a@other.com", Cfg())
    assert e.value.code == "EMAIL_DOMAIN"
    with rt.connect() as c:
        for kw, code in ((dict(password="short1!"), "PASSWORD_RULE"), (dict(name=" "), "NAME_REQUIRED")):
            with pytest.raises(SA.StaffError) as e:
                SA.create_account(c, S, **{"email": email(), "password": PW, "name": "이름", **kw})
            assert e.value.code == code
        em = make(rt)
        with pytest.raises(SA.StaffError) as e:
            SA.create_account(c, S, email=em.upper(), password=PW, name="x")
        assert e.value.code == "EMAIL_TAKEN"


def test_login_cookie_session_token_hashed_header_login_off_and_logout(adm, rt):
    em = make(rt)
    assert adm.get("/api/applicants?posting_code=JP-BE-01").status_code == 401                    # 로그인 전에는 막힘
    assert adm.get("/api/applicants?posting_code=JP-BE-01", headers={"X-Staff": "%EB%8B%B4%EB%8B%B9"}).status_code == 401   # 개발용 헤더 로그인은 꺼져 있다
    assert adm.get("/api/auth/me").json() == {"logged_in": False, "email": None, "name": None}
    bad = login(adm, em, "Wrong123!")
    ghost = login(adm, email(), "Wrong123!")
    assert bad.status_code == ghost.status_code == 401 and bad.json() == ghost.json()            # 이메일 존재 여부를 알려 주지 않는다
    r = login(adm, em)
    assert r.status_code == 200
    ck = r.headers["set-cookie"].lower()
    assert "ad_session=" in ck and "httponly" in ck and "samesite=lax" in ck
    token = adm.cookies.get(SA.COOKIE)
    with rt.connect() as c:
        hashes = [x[0] for x in c.execute("SELECT token_hash FROM staff_sessions").fetchall()]
    assert token and token not in hashes                                                         # 원문은 DB에 없다(sha256 해시만)
    assert adm.get("/api/auth/me").json()["email"] == em
    assert adm.get("/api/applicants?posting_code=JP-BE-01").status_code == 200                    # 쿠키로 통과
    assert adm.post("/api/auth/logout").status_code == 200
    assert adm.get("/api/auth/me").json()["logged_in"] is False
    adm.cookies.set(SA.COOKIE, token)                                                            # 로그아웃한 토큰은 더 못 쓴다
    assert adm.get("/api/applicants?posting_code=JP-BE-01").status_code == 401


def test_disabled_account_password_change_and_lockout(adm, rt):
    em = make(rt)
    login(adm, em)
    other = TestClient(adm.app)
    login(other, em)                                                                             # 다른 기기
    with rt.connect() as c:
        SA.set_password(c, S, email=em, password="Newpass!2027")
    assert adm.get("/api/auth/me").json()["logged_in"] is False and other.get("/api/auth/me").json()["logged_in"] is False   # 비밀번호를 바꾸면 모든 세션이 끊긴다
    assert login(adm, em).status_code == 401 and login(adm, em, "Newpass!2027").status_code == 200
    with rt.connect() as c:
        SA.set_active(c, email=em, active=False)
    assert adm.get("/api/auth/me").json()["logged_in"] is False                                  # 비활성하면 세션이 끊기고
    assert login(adm, em, "Newpass!2027").status_code == 401                                     # 로그인도 막힌다(실패 응답은 똑같다)
    SA._fails.clear()
    em2 = make(rt)
    for _ in range(S.get("staff.login_max_fails")):
        login(adm, em2, "Wrong123!")
    locked = login(adm, em2)
    assert locked.status_code == 429 and locked.json()["error"] == "LOGIN_LOCKED"                # 맞는 비밀번호도 잠시 막힌다
    SA._fails.clear()


def _invite_ready(conn, new_app):
    app = new_app("T01_kim")
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    return app


def test_decisions_record_the_login_email_and_invite_mail_is_sent_and_logged(adm, rt, conn, new_app):
    em = make(rt)
    login(adm, em)
    app = _invite_ready(conn, new_app)
    rt.mailer = FakeMailer("sent")
    try:
        r = adm.post(f"/api/invite/{app}")
        assert r.status_code == 200 and r.json()["mail"] == {"status": "sent", "error": None}
        tok = r.json()["token"]
        assert conn.execute("SELECT sent_by FROM coding_invite WHERE application_id=%s", (app,)).fetchone()[0] == em      # 결정자 기록 = 로그인 이메일
        to, subject, body = rt.mailer.sent[0]
        assert "응시 안내" in subject and f"http://applicant.test/#/exam?token={tok}" in body
        assert not any(w in body for w in ("점수", "추천", "합격", "순위", "평가 의견"))                                          # 점수·AI 근거를 넣지 않는다
        log = conn.execute("SELECT kind, status, backend, to_masked, error, sent_by FROM mail_log WHERE application_id=%s", (app,)).fetchone()
        assert log[:3] == ("invite", "sent", "smtp") and log[3].startswith(to[0] + "***@") and log[4] is None and log[5] == em
        assert tok not in str(log) and to not in str(log)                                                                 # 토큰·전체 주소는 기록에 없다
        app2 = _invite_ready(conn, new_app)                                                                               # 메일이 실패해도 안내 발송(상태 invite_sent)은 되돌리지 않는다
        rt.mailer = FakeMailer(boom="SMTP_TIMEOUT")
        r = adm.post(f"/api/invite/{app2}")
        assert r.status_code == 200 and r.json()["mail"] == {"status": "failed", "error": "SMTP_TIMEOUT"} and r.json()["token"]
        assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app2,)).fetchone()[0] == "invite_sent"
        assert conn.execute("SELECT status, error FROM mail_log WHERE application_id=%s", (app2,)).fetchone() == ("failed", "SMTP_TIMEOUT")
        conn.execute("UPDATE candidate_pii SET email=NULL WHERE candidate_id=(SELECT candidate_id FROM applications WHERE application_id=%s)", (app,))
        assert MAIL.send_logged(conn, FakeMailer(), app, "invite", em, lambda n: ("s", "b"))["error"] == "NO_EMAIL"           # 주소가 없으면 실패로 기록
    finally:
        rt.mailer = None


def test_notice_mail_records_the_notice_only_when_really_sent(adm, rt, conn, new_app):
    em = make(rt)
    login(adm, em)
    app = new_app("T01_kim")
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="reject", decided_by="담당관A", reason="요건 부족")).flag is None
    mine = [d for d in adm.get("/api/notices/due").json() if d["application_id"] == app]
    assert len(mine) == 1 and (mine[0]["kind"], mine[0]["stage"]) == ("reject", "screening")
    notice_rows = lambda: conn.execute("SELECT count(*) FROM applicant_notice WHERE application_id=%s", (app,)).fetchone()[0]   # noqa: E731
    try:
        rt.mailer = FakeMailer("outbox")                                                                                       # 발신함 저장은 발송이 아니다
        r = adm.post(f"/api/notices/{app}/send").json()
        assert r["status"] == "outbox" and r["recorded"] is False and notice_rows() == 0
        rt.mailer = FakeMailer(boom="SMTP_AUTH")
        r = adm.post(f"/api/notices/{app}/send").json()
        assert r["status"] == "failed" and r["recorded"] is False and notice_rows() == 0
        assert any(d["application_id"] == app for d in adm.get("/api/notices/due").json())
        rt.mailer = FakeMailer("sent")
        r = adm.post(f"/api/notices/{app}/send").json()
        assert r["status"] == "sent" and r["recorded"] is True and notice_rows() == 1
        body = rt.mailer.sent[0][2]
        assert "함께하지 못하게" in body and not any(w in body for w in ("점수", "AI", "요건 부족", "순위"))                    # 사유·AI 근거는 메일에 없다
        assert not any(d["application_id"] == app for d in adm.get("/api/notices/due").json())                                  # 보낸 뒤에는 목록에서 빠진다
        assert adm.post(f"/api/notices/{app}/send").status_code == 409                                                         # 두 번 보내지 않는다
        rows = adm.get(f"/api/mail-log?application_id={app}").json()
        assert [x["status"] for x in rows] == ["sent", "failed", "outbox"] and all("body" not in x and "subject" not in x for x in rows)
    finally:
        rt.mailer = None
    assert adm.post(f"/api/notices/{app + 99999}/send").status_code == 409
    assert TestClient(adm.app).get("/api/notices/due").status_code == 401                                                         # 로그인 필요


def test_mailer_file_backend_writes_an_eml_and_smtp_needs_configuration(tmp_path, monkeypatch):
    class Cfg:
        def get(self, k):
            return str(tmp_path) if k == "mail.outbox_dir" else S.get(k)
    m = MAIL.Mailer(Cfg(), backend="file")
    assert m.send("a@b.com", "제목", "본문 내용") == "outbox"
    files = list(tmp_path.glob("*.eml"))
    assert len(files) == 1 and files[0].stat().st_size > 0                                                                         # 실제 발송이 아니라 파일로만
    for k in ("MAIL_HOST", "MAIL_PORT", "MAIL_USER", "MAIL_PASSWORD", "MAIL_FROM"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(MAIL.MailError) as e:
        MAIL.Mailer(Cfg(), backend="smtp").send("a@b.com", "s", "b")
    assert e.value.code == "MAIL_NOT_CONFIGURED"                                                                                  # 설정이 없으면 보내지 않는다
    with pytest.raises(MAIL.MailError) as e:
        MAIL.Mailer(Cfg(), backend="pigeon").send("a@b.com", "s", "b")
    assert e.value.code == "MAIL_BACKEND"
    assert MAIL.mask("doyun.kim@example.com") == "d***@example.com" and MAIL.mask("") == "***"
    for kind in ("reject", "hold", "no_show"):
        subj, body = MAIL.compose_notice(kind, "정돌 테크", "김도윤", 3)
        assert subj and "김도윤" in body and "3일" in body
    with pytest.raises(ValueError):
        MAIL.compose_notice("pass", "정돌 테크", "x", 3)


def test_dev_login_exists_only_in_test_mode_and_uses_env_account(rt, monkeypatch):
    """ADM-001 '시험 계정 바로 로그인': 시험 모드에서만 경로가 있고, 계정은 환경변수(STAFF_DEV_EMAIL·STAFF_DEV_PASSWORD)에서 읽는다. 운영(시험 모드 아님)에는 경로가 없다."""
    monkeypatch.delenv("STAFF_DEV_HEADER", raising=False)
    em = make(rt)
    with TestClient(create_admin_app(rt, test_mode=False)) as prod:
        assert prod.get("/api/config").json()["test_mode"] is False
        assert prod.post("/api/auth/dev-login").status_code in (404, 405)                 # 운영: 경로 없음
    with TestClient(create_admin_app(rt, test_mode=True)) as dev:
        assert dev.get("/api/config").json()["test_mode"] is True
        monkeypatch.delenv("STAFF_DEV_EMAIL", raising=False)
        monkeypatch.delenv("STAFF_DEV_PASSWORD", raising=False)
        assert dev.post("/api/auth/dev-login").json()["error"] == "DEV_LOGIN_NOT_SET"      # 설정이 없으면 안내만
        monkeypatch.setenv("STAFF_DEV_EMAIL", em)
        monkeypatch.setenv("STAFF_DEV_PASSWORD", "wrong-password")
        assert dev.post("/api/auth/dev-login").status_code == 401                           # 틀린 비밀번호는 통과하지 못한다
        monkeypatch.setenv("STAFF_DEV_PASSWORD", PW)
        assert dev.post("/api/auth/dev-login").json() == {"ok": True}
        me = dev.get("/api/auth/me").json()
        assert me["logged_in"] is True and me["email"] == em


def test_posting_requirements_and_names_need_staff_login(adm, rt):
    """평가 기준(HRQ 요건) 조회는 담당관 로그인이 있어야 한다."""
    assert adm.get("/api/postings/JP-ANY/requirements").status_code == 401
    em = make(rt)
    assert login(adm, em).status_code == 200
    r = adm.get("/api/postings/JP-ANY/requirements")
    assert r.status_code == 200 and r.json() == []                                           # 없는 공고는 빈 목록
