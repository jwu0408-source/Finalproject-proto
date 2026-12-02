"""웹 API로 지원자 한 명이 접수 → 1차 → 코딩 → 화상 → S3 → 공고 순위 → 최종 결정까지 가는 길 (실제 DB·PostgresSaver·가짜 LLM). S0_TEST_URL 필요.
PDF 추출은 실제 PDF의 글자 층을 읽고, 온프레미스 LLM만 가짜(정제 JSON을 돌려줌)."""
import json
import random
import re
import time
from urllib.parse import quote
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from interview_app.config import load_settings
from interview_app.llm.providers import FakeProvider
from interview_app.llm.router import LLMRouter
from interview_app.runtime import Runtime
from interview_app.s1 import exam
from interview_app.s1.engine import problems as PR
from problem_leak import problem_leaks
from interview_app.web.app import create_app
from conftest import needs_db, DB_LAB
from test_s0_flow import REQ, reply_hold
from test_s1_graph import SOLUTION, make_llm, pool, reply_for  # noqa: F401  (pool: 문제 풀 적재 고정물)
from test_s2_graph import ANS, Fake
from test_s3_graph import GATE_OK, judge_json
from test_s3_posting import close, pair_reply, posting  # noqa: F401

pytestmark = needs_db
S = load_settings()
ROOT = Path(__file__).resolve().parents[1]
PDF = ROOT / "이력서_김도윤_v0.3_수정본.pdf"
S1_MARKERS = ('"solution2"', "코드 검사 전문가", "코드 리뷰어", '{"q3":')


def dispatcher(s2: Fake, resume_json: str):
    s1 = reply_for()
    rank = pair_reply()

    def f(prompt: str) -> str:
        if "이력서 양식(v0.3)" in prompt:
            return resume_json
        if "비교 보조" in prompt:
            return rank(prompt)
        if "종합 평가 위원" in prompt:
            return judge_json()
        if "## 지원자 이력서" in prompt and REQ.search(prompt):
            return reply_hold(prompt)
        if any(m in prompt for m in S1_MARKERS):
            return s1(prompt)
        return s2(prompt)
    return f


@pytest.fixture
def client(s0_db_url, posting, monkeypatch):
    ref = json.loads((DB_LAB / "fixtures" / "T01_kim.json").read_text(encoding="utf-8"))
    for k in ("candidate_code", "posting_code", "as_of", "form_version", "file_name", "file_sha256"):
        ref.pop(k, None)
    f = dispatcher(Fake(totals=(95,)), json.dumps(ref, ensure_ascii=False))
    ext = FakeProvider(f, name="anthropic", model="fake-ext", is_onprem=False)
    on = FakeProvider(f, name="ollama", model="fake-on", is_onprem=True)
    router = LLMRouter(S, external=ext, onprem=on)
    llm, _ = make_llm(f, onprem_reply=f)
    monkeypatch.setattr("interview_app.s3.load._gate", lambda *a, **k: GATE_OK)          # 이 시험은 코딩 점수 기준과 무관하게 추천 경로를 본다
    real_start = exam.start_exam
    monkeypatch.setattr(exam, "start_exam", lambda conn, app, rng=None: real_start(conn, app, random.Random(E2E_SEED)))   # 고정 시드: 응시 링크 접속 때 배정되는 1·2번이 매번 같다
    with Runtime(S, s0_db_url, router, s1_llm=llm) as rt:
        with TestClient(create_app(rt, test_mode=True)) as c:
            c.posting = posting
            em = f"e2e{time.time_ns()}@example.com"                                                     # 지원은 로그인이 필요하다(accounts.apply_requires_login=true): 가입·로그인한 상태로 시작
            assert c.post("/api/account/signup", json={"email": em, "password": "Passw0rd!", "name": "김도윤", "phone": "010-1234-5678", "agree": True}).status_code == 200
            assert c.post("/api/account/login", json={"email": em, "password": "Passw0rd!"}).status_code == 200
            yield c


E2E_SEED = 20261113                                                                    # 1·2번 문제 배정을 결정적으로 만드는 고정 시드(문제 풀에서 뽑는 순서가 매번 같다)
H = {"X-Staff": quote("담당관A")}           # 헤더에는 한글이 못 실려 퍼센트 인코딩


def status(client, app):
    with client.app.state.rt.connect() as c:
        return c.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0]


def test_staff_endpoints_need_a_staff_name_and_exam_endpoints_need_the_invite_token(client):
    assert client.get("/api/admin/postings").status_code == 401
    assert client.get("/api/admin/postings", headers=H).status_code == 200
    assert client.get("/api/exam/1/problem/1").status_code == 401
    assert client.get("/api/exam/1/problem/1", headers={"X-Invite-Token": "nope"}).status_code in (403, 409)
    assert client.get("/healthz").json() == {"ok": True, "test_mode": True}
    # 읽기 전용 목록·뷰 API는 모두 200 (칸 이름 오타 방지)
    assert client.get("/api/postings").status_code == 200
    assert client.get(f"/api/admin/applications?posting_code={client.posting}", headers=H).status_code == 200
    assert client.get(f"/api/admin/postings/{client.posting}/ranking", headers=H).status_code == 200


def test_non_pdf_and_scanned_pdf_are_refused_with_a_code(client):
    r = client.post("/api/apply", data={"posting_code": client.posting}, files={"file": ("a.pdf", b"not a pdf", "application/pdf")})
    assert r.status_code == 422 and r.json()["error"] == "EXTRACT_NOT_PDF"


def test_one_applicant_goes_from_pdf_to_final_decision(client):
    # ── 접수: PDF 글자 층 → (가짜 온프레미스) 추출 → 검증 → 저장 ──
    r = client.post("/api/apply", data={"posting_code": client.posting, "consent_overseas": "false"},
                    files={"file": (PDF.name, PDF.read_bytes(), "application/pdf")})
    assert r.status_code == 200, r.text
    app = r.json()["application_id"]
    assert status(client, app) == "submitted"

    # ── 1차: AI 평가 → ⏸ → 담당관 결정(통과) ──
    out = client.post(f"/api/admin/screening/{app}/start", headers=H).json()
    assert out["question"] is None and status(client, app) == "submitted"                # 결정 전에는 상태 그대로
    assert client.get(f"/api/admin/screening/{app}", headers=H).json()
    docs = {d["application_id"]: d for d in client.get("/api/admin/documents", params={"posting_code": client.posting}, headers=H).json()}
    lab = docs[app]["labels"]                                                            # 1차 결정 표: 요건별 판정·이유(비추천 사유가 모두 같아 보이지 않게)
    assert lab and {"requirement_id", "kind", "requirement", "label", "reason", "quote"} <= set(lab[0]) and all(l["label"] in ("충족", "부분", "부족", "근거 없음") for l in lab)
    bad = client.post(f"/api/admin/screening/{app}/decision", headers=H, json={"decision": "pass", "reason": "  "})
    assert bad.status_code == 422 and "사유" in bad.json()["detail"]                       # 사유 없는 결정은 서버가 먼저 거절한다(예전엔 그래프가 조용히 무시해 '반영 안 됨'이 됐다)
    assert status(client, app) == "submitted"
    assert client.post(f"/api/admin/screening/{app}/decision", headers=H, json={"decision": "pass", "reason": "요건 충족"}).json()["outcome"] == "pass"
    assert status(client, app) == "coding_waiting"

    # ── 응시 안내: 토큰은 한 번만 ──
    token = client.post(f"/api/admin/invite/{app}", headers=H).json()["token"]
    assert status(client, app) == "invite_sent"
    T = {"X-Invite-Token": token}
    assert client.post("/api/exam/open", json={"token": "wrong"}).status_code == 403
    opened = client.post("/api/exam/open", json={"token": token}).json()
    assert opened["application_id"] == app and status(client, app) == "coding"
    assigned = {int(k): v[0] for k, v in opened["assigned"].items()}                                  # 고정 시드로 배정된 1·2번 문제 id
    assert client.post("/api/exam/open", json={"token": token}).json()["assigned"] == opened["assigned"]       # 재접속은 같은 문제
    assert client.get(f"/api/exam/{app}/problem/1", headers={"X-Invite-Token": "x"}).status_code == 403
    info = client.get(f"/api/exam/{app}/info", headers=T).json()                                   # 응시 화면 값은 설정·DB에서 읽는다
    assert info["coding_minutes"] == 90 and info["coding_langs"] == ["python", "java"] and info["max_items"] == S.get("interview.max_items") and info["device_tries"] >= 1
    assert info["reconnect"] == S.get("interview.reconnect") and info["reconnect"]["pause_budget_s"] > 0       # 면접 중 끊김 복구 값도 설정에서 내려간다
    assert client.get(f"/api/exam/{app}/info").status_code == 401

    # ── 코딩 1·2번 (시험 모드: 모범 답안) ──
    for slot in (1, 2):
        p = client.get(f"/api/exam/{app}/problem/{slot}", headers=T).json()
        assert p and problem_leaks(p, PR.get(assigned[slot])) == []                              # 정답 코드·비공개 케이스·등급·유형이 API 응답에 없다(직접 확인; 풀 전체는 test_problem_pool_leak.py)
        ans = client.get(f"/api/test/model-answer/{app}/{slot}", headers=T).json()
        res = client.post(f"/api/exam/{app}/submit", headers=T, json={"slot": slot, "lang": "python", "code": ans["code"], "note": "설명"}).json()
        assert res["pass"] == 100
    assert client.post(f"/api/exam/{app}/ct12-done", headers=T).status_code == 202               # 3번 준비는 뒤에서
    assert client.get(f"/api/exam/{app}/ct3-status", headers=T).json() == {"ready": True}
    p3 = client.get(f"/api/exam/{app}/problem/3", headers=T).json()
    assert p3
    assert client.post(f"/api/exam/{app}/submit", headers=T, json={"slot": 3, "lang": "python", "code": SOLUTION, "note": "합을 누적"}).json()["pass"] == 100
    assert client.post(f"/api/exam/{app}/ct3-done", headers=T).json() == {"done": True}
    with client.app.state.rt.connect() as c:
        assert c.execute("""SELECT count(*) FROM coding_result r JOIN coding_session s USING (session_id) WHERE s.application_id=%s""", (app,)).fetchone()[0] == 1

    # ── 화상 10문항 ──
    q = client.post(f"/api/interview/{app}/start", headers=T).json()["question"]
    assert q and status(client, app) == "interview" and "min_tier" not in q and "score" not in json.dumps(q)
    q_again = client.post(f"/api/interview/{app}/start", headers=T, json={"consent_api": True}).json()["question"]   # 새로고침: 다시 시작하지 않고 같은 질문에서 이어진다
    assert q_again and q_again["item"] == q["item"] and q_again["question"] == q["question"]
    n = 1
    while q:
        assert q["item"] <= q["total"] and q["question"]
        out = client.post(f"/api/interview/{app}/answer", headers=T, json={"text": ANS}).json()
        q, n = out["question"], n + 1
        assert n < 30
    assert out["done"]
    assert status(client, app) == "interview"

    # ── S3 보고서 → 공고 마감 → 순위 → 최종 결정 ──
    rep = client.post(f"/api/admin/evaluate/{app}", headers=H).json()
    assert rep["report_status"] == "ok" and status(client, app) == "report_ready"
    shown = client.get(f"/api/admin/report/{app}", headers=H).json()
    assert shown and shown[0]["conclusion"] == "recommend"
    assert client.post(f"/api/admin/postings/{client.posting}/decision", headers=H,
                       json={"decision": "pass", "reason": "추천", "report_id": rep["report_id"]}).json()["flags"]    # 마감 전 결정은 DB가 거절
    assert status(client, app) == "report_ready"
    assert client.post(f"/api/admin/postings/{client.posting}/close", headers=H, json={"reason": "시험 마감"}).json() == {"closed": True}
    assert client.post(f"/api/admin/postings/{client.posting}/rank", headers=H).json()["waiting"] is True
    rk = client.get(f"/api/admin/postings/{client.posting}/ranking", headers=H).json()
    assert [r["application_id"] for r in rk] == [app] and rk[0]["preliminary"] is True
    done = client.post(f"/api/admin/postings/{client.posting}/decision", headers=H,
                       json={"decision": "pass", "reason": "최종 합격", "report_id": rep["report_id"]}).json()
    assert done["outcome"] == "pass" and done["open_reports"] == 0
    assert status(client, app) == "final_pass"


def test_two_applicants_can_open_their_exams_one_after_another(client, conn, new_app):
    """코딩 세션의 graph_thread_id는 지원 건마다 달라야 한다(같은 값을 넣으면 두 번째 지원자가 막힌다)."""
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    got = []
    for _ in range(2):
        app = new_app("T01_kim", posting=client.posting)
        assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
        conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        r = client.post("/api/exam/open", json={"token": issue_invite(conn, app, "담당관A")})
        assert r.status_code == 200 and r.json()["application_id"] == app, r.text
        got.append(app)
    threads = {r[0] for r in conn.execute("SELECT graph_thread_id FROM coding_session WHERE application_id = ANY(%s)", (got,))}
    assert threads == {f"S1-{a}" for a in got}


def test_test_mode_sample_answer_endpoint_reads_its_json_body(client, conn, new_app):
    """시험용 예시 답변 엔드포인트는 JSON 본문(question·situation)을 받아 온프레미스 모델이 쓴 글을 돌려준다(422가 아님)."""
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    app = new_app("T01_kim", posting=client.posting)
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    tok = issue_invite(conn, app, "담당관A")
    client.post("/api/exam/open", json={"token": tok})
    from interview_app.llm.providers import FakeProvider
    router = client.app.state.rt.router
    saved = router.onprem
    body = {"question": "주문 중복 처리를 어떻게 막으셨나요?", "situation": "결제 재요청"}
    try:
        bad = '{"role": "system", "content": "You are a helpful assistant."}'                          # 실제로 답변으로 저장되던 시스템 문구 되풀이
        router.onprem = FakeProvider([bad, '{"answer": "주문 번호를 유니크 키로 막았습니다."}'], name="ollama", model="fake", is_onprem=True)
        r = client.post(f"/api/test/interview-answer/{app}", headers={"X-Invite-Token": tok}, json=body)
        assert r.status_code == 200 and r.json()["text"] == "주문 번호를 유니크 키로 막았습니다.", r.text      # 첫 응답은 버리고 다시 해서 정상 답변을 받는다
        router.onprem = FakeProvider([bad], name="ollama", model="fake", is_onprem=True)
        assert client.post(f"/api/test/interview-answer/{app}", headers={"X-Invite-Token": tok}, json=body).status_code == 502   # 계속 틀리면 가짜 답을 저장하지 않고 실패로 알린다
    finally:
        router.onprem = saved
    assert client.post(f"/api/test/interview-answer/{app}", headers={"X-Invite-Token": tok}, json={}).status_code == 422       # 질문이 없으면 거절


def _window_posting(conn, base_code, exam_from_sql, close_sql):
    code = f"JP-TW{int(time.time() * 1000) % 10**9}"
    cols = "job_family, title, career_level, min_relevant_months, max_relevant_months, required_langs, topic, hrq_doc, headcount"
    conn.execute(f"""INSERT INTO job_postings (posting_code, {cols}, status, close_at, exam_from)
                     SELECT %s, {cols}, 'open', {close_sql}, {exam_from_sql} FROM job_postings WHERE posting_code=%s""", (code, base_code))
    return code


def _invite_for(conn, new_app, posting):
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    app = new_app("T01_kim", posting=posting)
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    return app, issue_invite(conn, app, "담당관A")


def _link_state(conn, app):
    return conn.execute("""SELECT i.used_at IS NOT NULL, a.status, (SELECT count(*) FROM coding_session s WHERE s.application_id = a.application_id)
                           FROM coding_invite i JOIN applications a USING (application_id) WHERE a.application_id=%s""", (app,)).fetchone()


def test_link_before_exam_from_is_not_used_up_and_opens_once_the_period_starts(client, conn, new_app):
    """DB exam_start_state() = not_yet 이면 API(POST /api/exam/open)가 응시 링크를 사용 처리하지 않는다(used_at·상태·코딩 세션 그대로).
    안내는 기간 전에 보내도 되고, 기간이 시작되면 같은 링크로 열린다."""
    code = _window_posting(conn, client.posting, "now() + interval '4 seconds'", "now() + interval '10 days'")
    app, tok = _invite_for(conn, new_app, code)
    assert conn.execute("SELECT exam_start_state(invite_id) FROM coding_invite WHERE application_id=%s", (app,)).fetchone()[0] == "not_yet"
    for _ in range(2):                                                                      # 여러 번 접속해도 링크는 그대로
        r = client.post("/api/exam/open", json={"token": tok})
        assert r.status_code == 409 and r.json()["error"] == "EXAM_NOT_YET" and r.json()["start_at"], r.text      # "응시 기간 아님 + 시작 시각"
        assert _link_state(conn, app) == (False, "invite_sent", 0)                          # 링크 미사용 · 상태 그대로 · 코딩 세션 없음
    time.sleep(4.5)
    r = client.post("/api/exam/open", json={"token": tok})
    assert r.status_code == 200 and r.json()["application_id"] == app, r.text
    assert _link_state(conn, app) == (True, "coding", 1)                                    # 기간이 시작되자 사용 처리·코딩 시작


def test_link_after_the_last_start_time_is_refused_but_a_started_exam_can_reconnect(client, conn, new_app):
    """마지막 시작 시각 = 기한 − expected_minutes. 그 뒤의 첫 접속은 막고(링크 미사용), 이미 시작한 응시는 다시 접속할 수 있다."""
    late = _window_posting(conn, client.posting, "now() - interval '1 hour'", "now() + interval '100 minutes'")       # 150분 필요한데 100분 남음
    a_late, tok_late = _invite_for(conn, new_app, late)
    r = client.post("/api/exam/open", json={"token": tok_late})
    assert r.status_code == 409 and r.json()["error"] == "EXAM_TOO_LATE" and r.json()["last_start_at"], r.text
    assert _link_state(conn, a_late) == (False, "invite_sent", 0)
    ok = _window_posting(conn, client.posting, "now() - interval '1 hour'", "now() + interval '160 minutes'")        # 10분 안에 시작하면 가능
    a_ok, tok_ok = _invite_for(conn, new_app, ok)
    assert client.post("/api/exam/open", json={"token": tok_ok}).status_code == 200
    old = conn.execute("SELECT expected_minutes FROM hiring_policy").fetchone()[0]
    conn.execute("UPDATE hiring_policy SET expected_minutes = 200")                          # 이제는 마지막 시작 시각이 지난 것이 된다
    try:
        assert conn.execute("SELECT exam_start_state(invite_id) FROM coding_invite WHERE application_id=%s", (a_ok,)).fetchone()[0] == "too_late"
        r = client.post("/api/exam/open", json={"token": tok_ok})                            # 이미 시작한 응시의 재접속은 허용
        assert r.status_code == 200 and r.json()["application_id"] == a_ok
    finally:
        conn.execute("UPDATE hiring_policy SET expected_minutes = %s", (old,))


def test_logged_in_apply_ties_the_candidate_blocks_the_same_posting_and_allows_another(client, conn):
    """계정(E-01) + 지원: 첫 지원에서 계정에 후보가 묶이고, 같은 공고 중복은 막고(D1-A), 다른 공고에는 같은 후보로 지원할 수 있다."""
    em = f"acc{time.time_ns()}@example.com"
    body = {"email": em, "password": "Passw0rd!", "name": "김도윤", "phone": "010-1234-5678", "agree": True}
    assert client.post("/api/account/signup", json=body).status_code == 200
    assert client.post("/api/account/login", json={"email": em, "password": "Passw0rd!"}).status_code == 200
    files = lambda: {"file": (PDF.name, PDF.read_bytes(), "application/pdf")}                                  # noqa: E731
    r1 = client.post("/api/apply", data={"posting_code": client.posting, "consent_overseas": "false"}, files=files())
    assert r1.status_code == 200, r1.text
    app1 = r1.json()["application_id"]
    cid = conn.execute("SELECT candidate_id FROM applicant_accounts WHERE lower(email)=lower(%s)", (em,)).fetchone()[0]
    assert cid and conn.execute("SELECT candidate_id FROM applications WHERE application_id=%s", (app1,)).fetchone()[0] == cid
    r2 = client.post("/api/apply", data={"posting_code": client.posting, "consent_overseas": "false"}, files=files())
    assert r2.status_code == 409 and r2.json()["error"] == "DUPLICATE_APPLICATION"                            # 같은 공고 중복만 막는다
    other = _window_posting(conn, client.posting, "NULL", "NULL")                                              # 같은 공고 정보를 복사한 다른 공고
    r3 = client.post("/api/apply", data={"posting_code": other, "consent_overseas": "false"}, files=files())
    assert r3.status_code == 200, r3.text                                                                     # 다른 공고는 가능(새 정책 없음)
    assert conn.execute("SELECT candidate_id FROM applications WHERE application_id=%s", (r3.json()["application_id"],)).fetchone()[0] == cid
    items = client.get("/api/account/applications").json()["items"]
    assert {x["posting_code"] for x in items} == {client.posting, other} and all(set(x) == {"posting_code", "title", "status", "submitted_at", "application_id", "editable"} for x in items)
    assert client.get("/api/account/me").json()["in_progress"] == 2


def test_heartbeat_is_recorded_only_with_this_applications_exam_token(client, conn, new_app):
    """POST /api/exam/{id}/heartbeat: 응시 링크 토큰을 검증한 뒤에만 기록한다. 토큰 없음 401, 다른 지원 건의 토큰 403, 응시 중이 아니면 409."""
    a1, tok1 = _invite_for(conn, new_app, client.posting)
    a2, tok2 = _invite_for(conn, new_app, client.posting)
    assert client.post(f"/api/exam/{a1}/heartbeat", headers={"X-Invite-Token": tok1}).status_code == 409            # 아직 링크를 열지 않음(응시 중 아님)
    for a, t in ((a1, tok1), (a2, tok2)):
        assert client.post("/api/exam/open", json={"token": t}).status_code == 200
    assert client.post(f"/api/exam/{a1}/heartbeat").status_code == 401                                               # 토큰 없음
    assert client.post(f"/api/exam/{a1}/heartbeat", headers={"X-Invite-Token": tok2}).status_code == 403            # 다른 지원 건의 토큰
    assert client.post(f"/api/exam/{a1}/heartbeat", headers={"X-Invite-Token": "nope"}).status_code == 403
    assert conn.execute("SELECT count(*) FROM exam_heartbeat WHERE application_id = ANY(%s)", ([a1, a2],)).fetchone()[0] == 0   # 거부된 요청은 기록하지 않는다
    assert client.post(f"/api/exam/{a1}/heartbeat", headers={"X-Invite-Token": tok1}).json() == {"ok": True}
    first = conn.execute("SELECT phase, last_seen_at FROM exam_heartbeat WHERE application_id=%s", (a1,)).fetchone()
    assert first[0] == "coding" and conn.execute("SELECT count(*) FROM exam_heartbeat WHERE application_id=%s", (a2,)).fetchone()[0] == 0
    time.sleep(0.05)
    client.post(f"/api/exam/{a1}/heartbeat", headers={"X-Invite-Token": tok1})
    rows = conn.execute("SELECT last_seen_at FROM exam_heartbeat WHERE application_id=%s", (a1,)).fetchall()
    assert len(rows) == 1 and rows[0][0] > first[1]                                                                  # 같은 줄이 갱신된다(이력 없음)
    conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (a1,))
    client.post(f"/api/exam/{a1}/heartbeat", headers={"X-Invite-Token": tok1})
    assert conn.execute("SELECT phase FROM exam_heartbeat WHERE application_id=%s", (a1,)).fetchone() == ("interview",)   # phase는 서버가 상태로 정한다
    info = client.get(f"/api/exam/{a1}/info", headers={"X-Invite-Token": tok1}).json()
    assert info["heartbeat_seconds"] == S.get("exam.heartbeat_seconds")


def _open_exam(client, conn, new_app, posting=None):
    app, tok = _invite_for(conn, new_app, posting or client.posting)
    assert client.post("/api/exam/open", json={"token": tok}).status_code == 200
    return app, {"X-Invite-Token": tok}


def test_server_error_during_the_exam_is_recorded_for_the_admin_badge_and_the_status_stays(client, conn, new_app, monkeypatch):
    """계정주 11-13(D3): 응시 중 서버 오류는 record_exam_error 로 기록하고(코딩 = coding_session.error_*, 화상 = interview_session.status='error'),
    담당관 화면에 '시스템 장애로 중단' 표시만 한다. 응답에 오류 본문을 싣지 않고, 상태는 그대로이며 기간이 끝나면 불참(D3)이다."""
    P = client.app.state.pipeline
    app, T = _open_exam(client, conn, new_app)
    assert conn.execute("SELECT count(*) FROM v_exam_system_failure WHERE application_id=%s", (app,)).fetchone()[0] == 0
    real_problem = P.problem

    def boom(*a, **k):
        raise RuntimeError("비밀 내부 오류 상세 password=1234")

    monkeypatch.setattr(P, "problem", boom)
    r = client.get(f"/api/exam/{app}/problem/1", headers=T)
    assert r.status_code == 500 and "비밀" not in r.text and "1234" not in r.text                  # 오류 본문은 응답에 없다
    err_at, note = conn.execute("SELECT error_at, error_note FROM coding_session WHERE application_id=%s", (app,)).fetchone()
    assert err_at is not None and note.startswith("RuntimeError · exam/problem") and "비밀" not in note and "1234" not in note
    assert status(client, app) == "coding"                                                         # 상태는 그대로
    monkeypatch.setattr(P, "problem", real_problem)
    # 담당관 화면: 지원자 현황·AI 면접 결과 목록에 표시만(읽기 전용)
    rows = client.get(f"/api/admin/applicants?posting_code={client.posting}", headers=H).json()
    assert [x["system_failure"] for x in rows if x["application_id"] == app] == [True]
    # 화상 도중 오류: interview_session.status='error'
    app2, T2 = _open_exam(client, conn, new_app)
    assert client.post(f"/api/interview/{app2}/start", headers=T2).json()["question"]
    monkeypatch.setattr(P, "answer", boom)
    assert client.post(f"/api/interview/{app2}/answer", headers=T2, json={"text": ANS}).status_code == 500
    assert conn.execute("SELECT status FROM interview_session WHERE application_id=%s", (app2,)).fetchone() == ("error",)
    assert conn.execute("SELECT phase FROM v_exam_system_failure WHERE application_id=%s", (app2,)).fetchone() == ("interview",)
    assert status(client, app2) == "interview"
    # 기간이 끝나면 불참 그대로(D3), 표시는 남는다
    from interview_app.batch import jobs as B
    conn.execute("UPDATE job_postings SET closed_at = now() - interval '2 hours', closed_by='담당관A' WHERE posting_code=%s", (client.posting,))
    assert {app, app2} <= set(B.no_show_ids(conn))
    B.run_no_show(conn)
    assert status(client, app) == "no_show" and status(client, app2) == "no_show"
    rows = client.get(f"/api/admin/applicants?posting_code={client.posting}", headers=H).json()
    assert {x["application_id"]: x["system_failure"] for x in rows if x["application_id"] in (app, app2)} == {app: True, app2: True}


def test_record_exam_error_ignores_applications_that_are_not_in_the_exam(conn, new_app):
    from interview_app.exam_errors import record_exam_error
    app = new_app("T01_kim")
    assert record_exam_error(conn, app, "RuntimeError · x") is None                                # 접수 상태: 기록하지 않는다
    assert record_exam_error(conn, 10**9, "x") is None


def test_consents_are_recorded_and_copied_once_into_the_session_snapshot(client, conn, new_app):
    """동의 화면 → applicant_consents(기록). 면접 시작 때 국외 전송 동의가 interview_session.consent_api(세션 스냅샷)로 한 번 복사된다(읽는 곳 하나)."""
    from interview_app.exam_errors import snapshot
    a1, T1 = _open_exam(client, conn, new_app)
    body = {"audio": True, "ai_eval": True, "overseas": False, "face_match": False, "affect": True}
    assert client.post(f"/api/exam/{a1}/consents", json={**body, "audio": False}, headers=T1).json()["error"] == "CONSENT_REQUIRED"    # 음성 녹음 동의 없이는 진행 불가
    assert client.post(f"/api/exam/{a1}/consents", json=body).status_code == 401                                                     # 토큰 필요
    assert client.post(f"/api/exam/{a1}/consents", json=body, headers=T1).status_code == 200
    assert snapshot(conn, a1) == {"audio": True, "ai_eval": True, "overseas": False, "privacy": True, "face_match": False, "affect": True}
    assert client.post(f"/api/exam/{a1}/start-dummy", headers=T1).status_code in (404, 405)                                           # (없는 경로 확인용)
    assert client.post(f"/api/interview/{a1}/start", headers=T1, json={"consent_api": True}).json()["question"]                       # client 값은 무시되고 기록이 쓰인다
    assert conn.execute("SELECT consent_api FROM interview_session WHERE application_id=%s", (a1,)).fetchone() == (False,)          # 세션 스냅샷 = 기록된 overseas
    client.post(f"/api/exam/{a1}/consents", json={**body, "overseas": True}, headers=T1)                                              # 시작 뒤 기록을 바꿔도 이미 복사된 스냅샷은 그대로
    assert conn.execute("SELECT consent_api FROM interview_session WHERE application_id=%s", (a1,)).fetchone() == (False,)
    a2, T2 = _open_exam(client, conn, new_app)
    client.post(f"/api/exam/{a2}/consents", json={**body, "overseas": True}, headers=T2)
    assert client.post(f"/api/interview/{a2}/start", headers=T2).json()["question"]
    assert conn.execute("SELECT consent_api FROM interview_session WHERE application_id=%s", (a2,)).fetchone() == (True,)
    a3, T3 = _open_exam(client, conn, new_app)                                                                                      # 동의 화면을 거치지 않은 옛 경로는 body 값
    assert client.post(f"/api/interview/{a3}/start", headers=T3, json={"consent_api": False}).json()["question"]
    assert conn.execute("SELECT consent_api FROM interview_session WHERE application_id=%s", (a3,)).fetchone() == (False,)


def test_extend_the_exam_window_through_the_admin_api(client, conn, new_app):
    """관리자 응시 기간 연장: close_at 만 늘리고 사유가 필수이며 exam_window_log 에 담당관 이름과 함께 남는다. 기간이 있는 공고의 지원 건 기한이 따라간다."""
    code = _window_posting(conn, client.posting, "now() - interval '1 hour'", "now() + interval '10 days'")
    app, tok = _invite_for(conn, new_app, code)
    inv = conn.execute("SELECT invite_id FROM coding_invite WHERE application_id=%s", (app,)).fetchone()[0]
    old = conn.execute("SELECT close_at FROM job_postings WHERE posting_code=%s", (code,)).fetchone()[0]
    new = conn.execute("SELECT %s::timestamptz + interval '2 days'", (old,)).fetchone()[0]
    assert client.post(f"/api/admin/postings/{code}/extend", json={"close_at": new.isoformat(), "reason": "장애 보상"}).status_code == 401             # 담당관 이름 필요
    short = conn.execute("SELECT %s::timestamptz - interval '1 day'", (old,)).fetchone()[0]
    r = client.post(f"/api/admin/postings/{code}/extend", headers=H, json={"close_at": short.isoformat(), "reason": "단축 시도"})
    assert r.status_code == 409 and r.json()["error"] == "EXAM_WINDOW_EXTEND_ONLY"                                                                      # 늘리는 것만
    r = client.post(f"/api/admin/postings/{code}/extend", headers=H, json={"close_at": new.isoformat(), "reason": "  "})
    assert r.status_code == 400 and r.json()["error"] == "REASON_REQUIRED"                                                                              # 사유 필수
    assert client.post(f"/api/admin/postings/{code}/extend", headers=H, json={"close_at": new.isoformat(), "reason": "지원자 장애 보상"}).status_code == 200
    assert conn.execute("SELECT close_at FROM job_postings WHERE posting_code=%s", (code,)).fetchone()[0] == new
    assert conn.execute("SELECT invite_expiry(%s)", (inv,)).fetchone()[0] == new                                                                        # 지원 건 기한이 연장을 따라간다
    log = client.get(f"/api/admin/postings/{code}/extensions", headers=H).json()
    assert len(log) == 1 and log[0]["changed_by"] == "담당관A" and log[0]["reason"] == "지원자 장애 보상" and log[0]["new_close_at"] > log[0]["old_close_at"]
    conn.execute("UPDATE job_postings SET closed_at = now() - interval '1 minute', closed_by='담당관A' WHERE posting_code=%s", (code,))
    far = conn.execute("SELECT %s::timestamptz + interval '5 days'", (new,)).fetchone()[0]
    r = client.post(f"/api/admin/postings/{code}/extend", headers=H, json={"close_at": far.isoformat(), "reason": "마감 뒤 연장 시도"})
    assert r.status_code == 409 and r.json()["error"] == "EXAM_WINDOW_CLOSED"                                                                           # 마감된 공고는 연장 불가


def test_exam_problem_assignment_is_deterministic_with_the_fixed_seed(client, conn, new_app):
    """E2E는 문제 배정을 고정 시드로 결정적으로 만든다: 서로 다른 지원 건이 같은 1·2번을 받고(유형은 겹치지 않음), 같은 건의 재접속도 그대로다."""
    got = []
    for _ in range(2):
        app, tok = _invite_for(conn, new_app, client.posting)
        r = client.post("/api/exam/open", json={"token": tok}).json()
        got.append({int(k): v[0] for k, v in r["assigned"].items()})
        assert {int(k): v[0] for k, v in client.post("/api/exam/open", json={"token": tok}).json()["assigned"].items()} == got[-1]
    assert got[0] == got[1] and set(got[0]) == {1, 2}
    assert PR.get(got[0][1])["type"] != PR.get(got[0][2])["type"]


def test_resume_edit_replaces_the_submission_only_while_editable_and_only_for_the_owner(client, conn):
    """지원서 수정(CAN-005): 접수 상태·1차 평가 전·마감 전에만, 내 지원 건만. 닫히면 409 RESUME_EDIT_CLOSED."""
    files = lambda: {"file": (PDF.name, PDF.read_bytes(), "application/pdf")}                                  # noqa: E731
    r1 = client.post("/api/apply", data={"posting_code": client.posting, "consent_overseas": "false"}, files=files())
    assert r1.status_code == 200, r1.text
    app = r1.json()["application_id"]
    mine = client.get("/api/account/applications").json()["items"]
    assert [x["application_id"] for x in mine] == [app] and mine[0]["editable"] is True
    stranger = TestClient(client.app)                                                                          # 로그인하지 않은 사람
    assert stranger.post(f"/api/account/applications/{app}/resume", files=files()).status_code == 401
    em = f"other{time.time_ns()}@example.com"                                                                  # 다른 계정
    assert stranger.post("/api/account/signup", json={"email": em, "password": "Passw0rd!", "name": "남", "phone": "010-0000-0000", "agree": True}).status_code == 200
    assert stranger.post("/api/account/login", json={"email": em, "password": "Passw0rd!"}).status_code == 200
    assert stranger.post(f"/api/account/applications/{app}/resume", files=files()).status_code == 404            # 남의 건은 없는 것처럼
    assert stranger.post(f"/api/account/applications/{app}/resume", files={"file": ("a.pdf", b"x", "application/pdf")}).status_code == 404
    r2 = client.post(f"/api/account/applications/{app}/resume", data={"consent_overseas": "false"}, files=files())
    assert r2.status_code == 200, r2.text
    new_app = r2.json()["application_id"]
    mine = client.get("/api/account/applications").json()["items"]
    assert len(mine) == 1 and mine[0]["application_id"] == new_app and status(client, new_app) == "submitted"      # 같은 공고에 행이 둘로 늘지 않는다
    assert client.post(f"/api/account/applications/{new_app}/resume", files={"file": ("a.pdf", b"not a pdf", "application/pdf")}).json()["error"] == "EXTRACT_NOT_PDF"
    assert client.get("/api/account/applications").json()["items"][0]["application_id"] == new_app             # 잘못된 파일은 기존 접수본을 건드리지 않는다
    client.post(f"/api/admin/screening/{new_app}/start", headers=H)                                            # 1차 평가가 시작되면 닫힌다
    assert client.get("/api/account/applications").json()["items"][0]["editable"] is False
    closed = client.post(f"/api/account/applications/{new_app}/resume", data={"consent_overseas": "false"}, files=files())
    assert closed.status_code == 409 and closed.json()["error"] == "RESUME_EDIT_CLOSED"


def test_inquiries_from_the_exam_link_and_the_account_reach_the_staff_list_and_can_be_marked_done(client, conn, new_app):
    """문의하기: 응시 링크 토큰(상태 무관)·로그인한 본인 건으로 받고, 담당관 목록에서 '처리 완료'. 상태·점수에는 영향이 없고, 길이·상한은 설정값."""
    a1, tok1 = _invite_for(conn, new_app, client.posting)
    a2, tok2 = _invite_for(conn, new_app, client.posting)
    T = lambda t: {"X-Invite-Token": t}                                                                       # noqa: E731
    before = status(client, a1)                                                                               # invite_sent: 응시 중이 아니어도 문의는 받는다
    assert client.post(f"/api/exam/{a1}/inquiries", json={"kind": "device", "body": "카메라가 안 켜져요"}).status_code == 401
    assert client.post(f"/api/exam/{a1}/inquiries", headers=T(tok2), json={"kind": "device", "body": "x"}).status_code == 403   # 다른 건의 토큰
    r = client.post(f"/api/exam/{a1}/inquiries", headers=T(tok1), json={"kind": "device", "body": " 카메라가 안 켜져요 "})
    assert r.status_code == 200, r.text
    iq = r.json()["inquiry_id"]
    assert status(client, a1) == before                                                                       # 상태는 그대로
    assert client.post(f"/api/exam/{a1}/inquiries", headers=T(tok1), json={"kind": "bad", "body": "x"}).json()["error"] == "INQUIRY_KIND"
    assert client.post(f"/api/exam/{a1}/inquiries", headers=T(tok1), json={"kind": "other", "body": "   "}).json()["error"] == "INQUIRY_EMPTY"
    assert client.post(f"/api/exam/{a1}/inquiries", headers=T(tok1), json={"kind": "other", "body": "가" * (S.get("inquiries.max_body_chars") + 1)}).json()["error"] == "INQUIRY_TOO_LONG"
    for _ in range(S.get("inquiries.max_open_per_application") - 1):
        assert client.post(f"/api/exam/{a1}/inquiries", headers=T(tok1), json={"kind": "other", "body": "또 문의"}).status_code == 200
    capped = client.post(f"/api/exam/{a1}/inquiries", headers=T(tok1), json={"kind": "other", "body": "상한 초과"})
    assert capped.status_code == 429 and capped.json()["error"] == "INQUIRY_LIMIT"                              # 처리 전 문의 상한
    # 담당관 목록: 이름·연락처를 함께 본다. 처리 완료로 표시하면 미처리 목록에서 빠진다.
    assert client.get("/api/admin/inquiries").status_code == 401                                              # 담당관 헤더 필요
    rows = client.get("/api/admin/inquiries", headers=H).json()
    mine = [x for x in rows if x["inquiry_id"] == iq]
    assert len(mine) == 1 and mine[0]["body"] == "카메라가 안 켜져요" and mine[0]["kind"] == "device" and mine[0]["application_id"] == a1 and mine[0]["answered_at"] is None
    assert client.post(f"/api/admin/inquiries/{iq}/answered", headers=H).json() == {"ok": True}
    assert client.post(f"/api/admin/inquiries/{iq}/answered", headers=H).status_code == 409                    # 두 번 처리 표시 안 됨
    assert iq not in [x["inquiry_id"] for x in client.get("/api/admin/inquiries", headers=H).json()]
    done = [x for x in client.get("/api/admin/inquiries?open_only=false", headers=H).json() if x["inquiry_id"] == iq][0]
    assert done["answered_by"] == "담당관A" and done["answered_at"]
    assert client.post(f"/api/exam/{a1}/inquiries", headers=T(tok1), json={"kind": "other", "body": "처리 뒤 새 문의"}).status_code == 200     # 처리하면 상한 여유가 생긴다
    # 로그인한 본인 건: 내 건만, 로그인 필요
    files = {"file": (PDF.name, PDF.read_bytes(), "application/pdf")}
    mine_app = client.post("/api/apply", data={"posting_code": client.posting, "consent_overseas": "false"}, files=files).json()["application_id"]
    assert client.post("/api/account/inquiries", json={"application_id": mine_app, "kind": "other", "body": "지원서 질문"}).status_code == 200
    assert client.post("/api/account/inquiries", json={"application_id": a2, "kind": "other", "body": "남의 건"}).status_code == 404
    anon = TestClient(client.app)
    assert anon.post("/api/account/inquiries", json={"application_id": mine_app, "kind": "other", "body": "x"}).status_code == 401


def _wav(seconds=1.0):
    import io as _io, wave as _wave
    b = _io.BytesIO()
    with _wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return b.getvalue()


def test_voice_answers_are_confirmed_by_the_applicant_and_silent_nostt_and_missing_stt_follow_fr76(client, conn, new_app):
    """음성 답변(IF-03·E-07): 녹음 → 서버 안에서 글(저장 안 함) → 확인 토큰·인식 글 → 지원자가 확인·수정 → 확정(answer-confirm)에서 S2 재개.
    말소리 없음 silent·변환 실패·깨진 파일 nostt 는 확인 없이 바로 다음 문항(FR-76), STT가 없으면 503. 평가에 쓰는 글은 확정한 글, 원본·수정률은 기록."""
    from test_stt import FakeModel
    from interview_app.stt import Transcriber
    rt = client.app.state.rt
    app, T = _open_exam(client, conn, new_app)
    assert client.get(f"/api/exam/{app}/info", headers=T).json()["stt"] is False
    assert client.post(f"/api/interview/{app}/start", headers=T).json()["question"]["item"] == 1
    audio = {"audio": ("a.wav", _wav(), "audio/wav")}
    assert client.post(f"/api/interview/{app}/answer-audio", headers=T, files=audio).status_code == 503
    rt.stt = Transcriber(S, model=FakeModel(texts=("저는 백엔드 개발자입니다.",)))
    turns = "SELECT t.answer_status FROM interview_turn t JOIN interview_session s ON s.session_id=t.session_id WHERE s.application_id=%s ORDER BY t.item"
    try:
        info = client.get(f"/api/exam/{app}/info", headers=T).json()
        assert info["stt"] is True and info["confirm_seconds"] == S.get("stt.confirm_seconds") and info["max_edit_ratio"] == S.get("stt.max_edit_ratio")
        assert client.post(f"/api/interview/{app}/answer-audio", headers=T, data={"kind": "bogus"}, files=audio).status_code == 400
        r = client.post(f"/api/interview/{app}/answer-audio", headers=T, files=audio).json()
        assert r["stt"]["status"] == "ok" and r["stt"]["text"] == "저는 백엔드 개발자입니다." and "question" not in r        # 아직 S2를 재개하지 않았다
        assert conn.execute(turns, (app,)).fetchall() == []
        tok = r["confirm"]["token"]
        ok = client.post(f"/api/interview/{app}/answer-confirm", headers=T, json={"token": tok, "text": "저는 백엔드 개발자 입니다!"}).json()   # 공백·문장부호만 달라 수정률 0
        assert ok["stt"]["status"] == "ok" and ok["stt"]["ratio"] == 0.0 and ok["question"]["item"] == 2
        row = conn.execute("SELECT t.answer, t.answer_raw, t.answer_edit_ratio, t.answer_source, t.answer_status FROM interview_turn t JOIN interview_session s ON s.session_id=t.session_id WHERE s.application_id=%s AND t.item=1", (app,)).fetchone()
        assert row == ("저는 백엔드 개발자 입니다!", "저는 백엔드 개발자입니다.", 0, "voice", "ok")                                          # 확정한 글이 답변, 원본·수정률은 기록
        assert client.post(f"/api/interview/{app}/answer-confirm", headers=T, json={"token": tok, "text": "x"}).status_code == 409          # 다음 문항이라 지난 토큰은 쓸 수 없다
        rt.stt = Transcriber(S, model=FakeModel(texts=()))                                                                    # 말소리 없음
        r = client.post(f"/api/interview/{app}/answer-audio", headers=T, files=audio).json()
        assert r["stt"]["status"] == "silent" and r["question"]["item"] == 3
        rt.stt = Transcriber(S, model=FakeModel(boom=RuntimeError("gpu")))                                                    # 변환 실패
        r = client.post(f"/api/interview/{app}/answer-audio", headers=T, files=audio).json()
        assert r["stt"] == {"status": "nostt", "error": "STT_FAILED"} and r["question"]["item"] == 4
        rt.stt = Transcriber(S, model=FakeModel())
        r = client.post(f"/api/interview/{app}/answer-audio", headers=T, files={"audio": ("a.webm", b"garbage" * 100, "audio/webm")}).json()
        assert r["stt"]["status"] == "nostt" and r["stt"]["error"] == "AUDIO_DECODE" and r["question"]["item"] == 5
        assert [x[0] for x in conn.execute(turns, (app,)).fetchall()] == ["ok", "silent", "nostt", "nostt"]
        assert client.post(f"/api/interview/{app}/answer-audio", files=audio).status_code == 401
    finally:
        rt.stt = None


def test_edit_ratio_limit_forged_tokens_and_expired_confirmation(client, conn, new_app, monkeypatch):
    """E-07: 수정 상한(30%)을 넘으면 거절하고 같은 문항에서 다시 확정할 수 있다. 위조·다른 응시 건의 토큰은 거절. 확인 시간이 지나면 원본 그대로 확정."""
    import time as _t
    from test_stt import FakeModel
    from interview_app.stt import Transcriber
    rt = client.app.state.rt
    app, T = _open_exam(client, conn, new_app)
    other, T2 = _open_exam(client, conn, new_app)
    client.post(f"/api/interview/{app}/start", headers=T)
    client.post(f"/api/interview/{other}/start", headers=T2)
    orig = "인덱스를 새로 설계해서 응답 시간을 절반으로 줄였습니다"
    rt.stt = Transcriber(S, model=FakeModel(texts=(orig,)))
    audio = {"audio": ("a.wav", _wav(), "audio/wav")}
    cnt = "SELECT count(*) FROM interview_turn t JOIN interview_session s ON s.session_id=t.session_id WHERE s.application_id=%s"
    try:
        tok = client.post(f"/api/interview/{app}/answer-audio", headers=T, files=audio).json()["confirm"]["token"]
        big = client.post(f"/api/interview/{app}/answer-confirm", headers=T, json={"token": tok, "text": "완전히 다른 내용으로 바꿔 썼습니다 전부"})
        assert big.status_code == 422 and big.json()["error"] == "EDIT_TOO_LARGE" and big.json()["ratio"] > S.get("stt.max_edit_ratio")
        assert conn.execute(cnt, (app,)).fetchone()[0] == 0                                                                            # 거절하면 아무것도 남지 않는다
        assert client.post(f"/api/interview/{app}/answer-confirm", headers=T, json={"token": tok + "x", "text": "a"}).status_code == 409   # 서명 위조
        assert client.post(f"/api/interview/{other}/answer-confirm", headers=T2, json={"token": tok, "text": "a"}).status_code == 409      # 다른 응시 건의 토큰
        small = client.post(f"/api/interview/{app}/answer-confirm", headers=T, json={"token": tok, "text": "인덱스를 새로 설계해서 응답시간을 절반으로 줄였습니다"}).json()
        assert small["stt"]["ratio"] == 0.0 and small["question"]["item"] == 2
        tok2 = client.post(f"/api/interview/{app}/answer-audio", headers=T, files=audio).json()["confirm"]["token"]
        real = _t.time
        monkeypatch.setattr("interview_app.web.applicant.time.time", lambda: real() + S.get("stt.confirm_seconds") + S.get("stt.confirm_grace_seconds") + 5)
        late = client.post(f"/api/interview/{app}/answer-confirm", headers=T, json={"token": tok2, "text": "엉뚱한 글"}).json()       # 확인 시간이 지나면 원본 그대로
        assert late["stt"]["expired"] is True and late["stt"]["text"] == orig and late["stt"]["ratio"] == 0.0
    finally:
        rt.stt = None


def test_text_answer_mode_opens_only_when_the_mic_alone_fails_the_limit_and_is_recorded(client, conn, new_app):
    """E-06: 화상 직전 점검에서 카메라·본인 확인은 통과하고 마이크만 한도만큼 실패하면 글로 답하기를 승인 없이 허용(서버가 device_check 기록으로 판정).
    카메라 실패가 섞이거나 한도 전이거나 통과한 적이 있으면 허용하지 않는다. 글 답변은 source=text·입력 시간이 기록되고 평가 글(answer)로 쓰인다."""
    from fastapi.testclient import TestClient
    from interview_app.web.applicant import create_applicant_app
    rt = client.app.state.rt
    limit = conn.execute("SELECT device_tries FROM hiring_policy WHERE id=1").fetchone()[0]
    with TestClient(create_applicant_app(rt, test_mode=False)) as prod:
        a1, T1 = _open_exam(client, conn, new_app)                                                   # 마이크만 한도만큼 실패
        assert prod.post(f"/api/interview/{a1}/start", headers=T1).json()["question"]
        mic_fail = {"camera": True, "mic": False}
        for n in range(limit - 1):
            r = prod.post(f"/api/exam/{a1}/device-check", headers=T1, json=mic_fail).json()
            assert r["tries"] == n + 1 and r["text_mode"] is False and r["ok"] is False
        assert prod.post(f"/api/interview/{a1}/answer", headers=T1, json={"text": "글 답", "kind": "answer"}).status_code == 403   # 한도 전에는 글 답변 불가
        r = prod.post(f"/api/exam/{a1}/device-check", headers=T1, json=mic_fail).json()
        assert r == {"recorded": True, "ok": False, "tries": limit, "limit": limit, "locked": True, "text_mode": True}
        assert prod.post(f"/api/exam/{a1}/device-check", headers=T1, json=mic_fail).json()["recorded"] is False                   # 한도 뒤는 기록 안 함
        assert prod.get(f"/api/exam/{a1}/info", headers=T1).json()["text_mode"] is True
        assert prod.post(f"/api/interview/{a1}/answer", headers=T1, json={"text": "   ", "kind": "answer"}).status_code == 400   # 빈 글
        out = prod.post(f"/api/interview/{a1}/answer", headers=T1, json={"text": "마이크가 안 돼서 글로 답합니다", "kind": "answer", "input_ms": 45300}).json()
        assert out["question"]["item"] == 2
        row = conn.execute("SELECT t.answer, t.answer_source, t.answer_input_ms, t.answer_raw, t.answer_edit_ratio, t.answer_status FROM interview_turn t JOIN interview_session s ON s.session_id=t.session_id WHERE s.application_id=%s AND t.item=1", (a1,)).fetchone()
        assert row == ("마이크가 안 돼서 글로 답합니다", "text", 45300, None, None, "ok")
        a2, T2 = _open_exam(client, conn, new_app)                                                   # 카메라 실패가 섞이면 허용하지 않는다(지금 규칙 그대로)
        prod.post(f"/api/interview/{a2}/start", headers=T2)
        for cam in (True, False, True)[:limit]:
            r = prod.post(f"/api/exam/{a2}/device-check", headers=T2, json={"camera": cam, "mic": False}).json()
        assert r["locked"] is True and r["text_mode"] is False
        assert prod.post(f"/api/interview/{a2}/answer", headers=T2, json={"text": "글 답", "kind": "answer"}).status_code == 403
        a3, T3 = _open_exam(client, conn, new_app)                                                   # 본인 확인 실패도 허용하지 않는다
        for _ in range(limit):
            r = prod.post(f"/api/exam/{a3}/device-check", headers=T3, json={"camera": True, "mic": False, "identity": False}).json()
        assert r["text_mode"] is False
        a4, T4 = _open_exam(client, conn, new_app)                                                   # 통과한 적이 있으면 더 기록하지 않는다
        assert prod.post(f"/api/exam/{a4}/device-check", headers=T4, json={"camera": True, "mic": True}).json()["ok"] is True
        assert prod.post(f"/api/exam/{a4}/device-check", headers=T4, json={"camera": True, "mic": False}).json()["recorded"] is False
        assert prod.post(f"/api/exam/{a4}/device-check", json={"camera": True, "mic": False}).status_code == 401                   # 토큰 필요


def test_text_answers_are_refused_outside_test_mode_but_no_text_events_are_not(client, conn, new_app):
    """운영(시험 모드 아님)에서는 글 답변(answer·timeout)을 받지 않는다 — 음성 면접이다. 무응답(silent)·인식 실패(nostt) 같은 글 없는 사건은 받는다."""
    from fastapi.testclient import TestClient
    from interview_app.web.applicant import create_applicant_app
    app, T = _open_exam(client, conn, new_app)
    assert client.post(f"/api/interview/{app}/start", headers=T).json()["question"]
    with TestClient(create_applicant_app(client.app.state.rt, test_mode=False)) as prod:
        assert prod.get(f"/api/exam/{app}/info", headers=T).json()["text_answers"] is False
        r = prod.post(f"/api/interview/{app}/answer", headers=T, json={"text": ANS, "kind": "answer"})
        assert r.status_code == 403 and "음성" in r.json()["detail"]
        assert prod.post(f"/api/interview/{app}/answer", headers=T, json={"text": ANS, "kind": "timeout"}).status_code == 403
        assert prod.post(f"/api/interview/{app}/answer", headers=T, json={"text": "", "kind": "silent"}).json()["question"]["item"] == 2


def test_admin_sees_raw_text_edit_ratio_and_badges_but_scoring_inputs_are_untouched(client, conn, new_app):
    """담당관 화면(ADM-033): 문항별 확정 글·인식 원본·수정률·글 입력 시간과 배지(수정률 높음·글로 답함)를 읽기 전용으로 본다. 평가 글은 확정한 글(answer)뿐이다."""
    from test_stt import FakeModel
    from interview_app.stt import Transcriber
    rt = client.app.state.rt
    app, T = _open_exam(client, conn, new_app)
    client.post(f"/api/interview/{app}/start", headers=T)
    orig = "인덱스를 새로 설계해서 응답 시간을 절반으로 줄였습니다"
    rt.stt = Transcriber(S, model=FakeModel(texts=(orig,)))
    try:
        tok = client.post(f"/api/interview/{app}/answer-audio", headers=T, files={"audio": ("a.wav", _wav(), "audio/wav")}).json()["confirm"]["token"]
    finally:
        rt.stt = None
    edited = "인덱스를 새로 설계해서 응답 시간을 절반으로 줄였습니다 확인"          # 오인식을 고친 것으로 가정(수정률 > 배지 기준, < 상한)
    r = client.post(f"/api/interview/{app}/answer-confirm", headers=T, json={"token": tok, "text": edited[:-3] + "했습니다"})
    assert r.status_code == 200 and r.json()["stt"]["ratio"] > 0
    rows = client.get(f"/api/admin/ai-reviews/{app}/turns", headers=H).json()
    t1 = rows[0]
    assert t1["answer"] == r.json()["stt"]["text"] and t1["answer_raw"] == orig and t1["answer_source"] == "voice" and t1["answer_edit_ratio"] == r.json()["stt"]["ratio"]
    assert t1["high_edit"] is (float(t1["answer_edit_ratio"]) >= S.get("stt.edit_badge_ratio")) and t1["answer_input_ms"] is None
    # 평가가 읽는 글은 확정한 글뿐: S2 State의 answer 와 DB answer 가 같고 원본은 평가 칸에 없다
    assert conn.execute("SELECT answer FROM interview_turn t JOIN interview_session s ON s.session_id=t.session_id WHERE s.application_id=%s AND t.item=1", (app,)).fetchone()[0] == t1["answer"] != orig
    # 목록 배지: 글로 답함(E-06)은 text_mode, 수정률 높음은 high_edit (점수 칸은 그대로 두고 표시만)
    sid = conn.execute("SELECT session_id FROM interview_session WHERE application_id=%s", (app,)).fetchone()[0]
    conn.execute("INSERT INTO interview_result (session_id, tech_score, recommendation) VALUES (%s, 71, 'extra_interview')", (sid,))
    conn.execute("UPDATE interview_turn SET answer_source='text', answer_raw=NULL, answer_edit_ratio=NULL, answer_input_ms=30000 WHERE session_id=%s AND item=1", (sid,))
    posting = conn.execute("SELECT posting_code FROM applications WHERE application_id=%s", (app,)).fetchone()[0]
    li = [x for x in client.get(f"/api/admin/ai-reviews?posting_code={posting}", headers=H).json() if x["application_id"] == app][0]
    assert li["text_mode"] is True and li["high_edit"] is False and float(li["tech_score"]) == 71                          # 점수는 그대로
    t1 = client.get(f"/api/admin/ai-reviews/{app}/turns", headers=H).json()[0]
    assert t1["answer_source"] == "text" and t1["answer_input_ms"] == 30000 and t1["answer_raw"] is None


def _model_answer(client, app, T, slot):
    return client.get(f"/api/test/model-answer/{app}/{slot}", headers=T).json()["code"]


def test_run_examples_streaming_submit_and_coding_summary_follow_the_screen_definition(client, conn, new_app):
    """CAN-010: 예제 실행 = 공개 예제의 입력·기대·내 출력·판정(채점·저장 없음, 비공개 케이스·정답 없음) / 제출 = 케이스마다 한 줄씩 NDJSON(n/100 게이지) 뒤 결과 /
    코딩을 마친 뒤 결과 요약은 통과 수·그룹별·언어·제출 횟수만(등급·환산 점수·정답 없음)."""
    app, T = _open_exam(client, conn, new_app)
    ref = _model_answer(client, app, T, 1)
    sub_rows = lambda: conn.execute("SELECT count(*) FROM coding_submission s JOIN coding_attempt a USING (attempt_id) JOIN coding_session c USING (session_id) WHERE c.application_id=%s", (app,)).fetchone()[0]   # noqa: E731
    # ── 예제 실행
    r = client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 1, "lang": "python", "code": ref})
    assert r.status_code == 200, r.text
    cases = r.json()["cases"]
    assert cases and all(set(c) == {"input", "expected", "output", "verdict", "error", "ms"} and c["verdict"] == "AC" for c in cases)           # 모범 답안은 예제를 모두 통과
    wrong = client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 1, "lang": "python", "code": "print(0)"}).json()["cases"]
    assert any(c["verdict"] != "AC" for c in wrong) and all(c["expected"] for c in wrong)
    ce = client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 1, "lang": "python", "code": "def ("}).json()["cases"]
    assert all(c["verdict"] == "CE" and c["error"] for c in ce)
    assert sub_rows() == 0                                                                                    # 예제 실행은 저장·채점에 반영되지 않는다
    assert client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 1, "lang": "ruby", "code": "x"}).status_code == 400
    assert client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 3, "lang": "python", "code": ref}).status_code == 409     # 배정 안 된 번호
    assert client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 1, "lang": "python", "code": "x" * (S.get("exam.run_max_code_chars") + 1)}).status_code == 400
    assert client.post(f"/api/exam/{app}/run", json={"slot": 1, "lang": "python", "code": ref}).status_code == 401
    leak = json.dumps(r.json(), ensure_ascii=False)
    assert "ref_python" not in leak and "grading" not in leak and len(cases) <= 5                              # 공개 예제만(채점 100개가 아님)
    # ── 제출(스트림)
    with client.stream("POST", f"/api/exam/{app}/submit-stream", headers=T, json={"slot": 1, "lang": "python", "code": ref, "note": "설명"}) as resp:
        assert resp.status_code == 200 and resp.headers["content-type"].startswith("application/x-ndjson")
        lines = [json.loads(x) for x in resp.iter_lines() if x.strip()]
    assert lines[0] == {"total": 100} and lines[-1].get("done", {}).get("pass") == 100                             # 처음에 전체 수, 마지막에 결과
    ks = [x for x in lines if "k" in x]
    assert len(ks) == 100 and sorted(x["k"] for x in ks) == list(range(100)) and {x["v"] for x in ks} == {"AC"}   # 케이스마다 한 줄
    assert sub_rows() == 1
    bad = client.post(f"/api/exam/{app}/submit-stream", headers=T, json={"slot": 1, "lang": "ruby", "code": "x"})
    assert json.loads(bad.text.strip().splitlines()[-1])["error"] == "LANGUAGE_UNAVAILABLE" and sub_rows() == 1   # 오류도 한 줄로, 저장 안 됨
    client.post(f"/api/exam/{app}/submit-stream", headers=T, json={"slot": 1, "lang": "python", "code": "print(0)"})           # 다시 제출: 마지막 제출이 반영
    # ── 결과 요약
    items = client.get(f"/api/exam/{app}/coding-summary", headers=T).json()["items"]
    one = [x for x in items if x["slot"] == 1][0]
    assert one["submissions"] == 2 and one["language"] == "python" and one["pass"] < one["total"] == 100 and len(one["groups"]) == 5
    assert set(one) == {"slot", "submissions", "language", "pass", "total", "groups"}                          # 등급·환산 점수·정답 칸 없음
    two = [x for x in items if x["slot"] == 2][0]
    assert two["submissions"] == 0 and two["pass"] == 0 and two["groups"] == []                                # 미제출은 0
    assert client.get(f"/api/exam/{app}/coding-summary").status_code == 401


def test_admin_posting_numbers_resume_original_and_coding_detail_follow_the_screen_definition(client, conn, new_app):
    """ADM-030·034·040: 지원 번호(공고마다 1번부터)·이력서 원본(인적사항은 담당자만)·코딩 결과 상세(요약·기준 충족·문항별 제출·코드·정답)를 읽기 전용으로 본다."""
    code = f"JP-NO{time.time_ns() % 10**9}"
    conn.execute("INSERT INTO job_postings (posting_code, title, job_family, career_level, min_relevant_months, max_relevant_months, required_langs, hrq_doc, topic) "
                 "SELECT %s, title, job_family, career_level, min_relevant_months, max_relevant_months, required_langs, hrq_doc, topic FROM job_postings WHERE posting_code=%s", (code, client.posting))
    a1, a2 = new_app("T01_kim", posting=code), new_app("T01_kim", posting=code)
    for path in (f"/api/admin/applicants?posting_code={code}", f"/api/admin/documents?posting_code={code}"):
        rows = client.get(path, headers=H).json()
        assert [x["application_id"] for x in rows] == [a1, a2] and [x["posting_no"] for x in rows] == [1, 2]                      # 공고마다 1번부터
    res = client.get(f"/api/admin/applicants/{a1}/resume", headers=H).json()
    assert res["pii"]["name"] == "김도윤" and res["pii"]["email"] and res["application"]["posting_code"] == code
    assert set(res["sections"]) == {"educations", "awards", "careers", "certs", "trainings", "skills", "projects", "essays"} and res["sections"]["careers"]
    assert client.get(f"/api/admin/applicants/{a1 + 999999}/resume", headers=H).status_code == 404
    assert client.get(f"/api/admin/applicants/{a1}/resume").status_code == 401
    # 코딩 결과 상세
    app, T = _open_exam(client, conn, new_app)
    assert client.get(f"/api/admin/coding/{app}", headers=H).status_code == 404                                                   # 결과가 아직 없다
    ref = _model_answer(client, app, T, 1)
    client.post(f"/api/exam/{app}/submit-stream", headers=T, json={"slot": 1, "lang": "python", "code": ref, "note": "코드 설명 원문"}).read()
    sid = conn.execute("SELECT session_id FROM coding_session WHERE application_id=%s", (app,)).fetchone()[0]
    conn.execute("INSERT INTO coding_result (session_id, q1_partial, q2_partial, q3_grade, q3_partial, q3_scaled, interview_band) VALUES (%s, 100, 50, 'L3', 80, 62, '중')", (sid,))
    d = client.get(f"/api/admin/coding/{app}", headers=H).json()
    r = d["result"]
    assert float(r["q3_scaled"]) == 62 and r["q3_grade"] == "L3" and float(r["gate_min"]) == 60 and r["gate_met"] is True                # 기준값은 DB(gate_coding_by_grade)에서
    assert [x["slot"] for x in d["items"]] == [1, 2]
    one, two = d["items"]
    assert one["submissions"] == 1 and one["last"]["pass"] == 100 and one["last"]["note"] == "코드 설명 원문" and one["last"]["language"] == "python" and one["answer_python"] and one["title"]
    assert two["submissions"] == 0 and two["last"] is None                                                                        # 미제출
    conn.execute("UPDATE coding_result SET q3_scaled = 55 WHERE session_id=%s", (sid,))
    assert client.get(f"/api/admin/coding/{app}", headers=H).json()["result"]["gate_met"] is False
    assert client.get(f"/api/admin/coding/{app}").status_code == 401


def test_problem_bank_lists_problems_and_practice_is_not_recorded(client, conn, new_app):
    """ADM-035: 문제 은행 목록·상세(정답·오답·채점 표본 수) 읽기 전용, 관리자 미리 풀기는 응시 기록(coding_submission)에 쓰지 않고 틀린 케이스 최대 3개를 보여 준다."""
    rows = client.get("/api/admin/coding-problems", headers=H).json()
    assert rows and all(set(x) >= {"problem_id", "version", "slot", "grade", "type", "origin", "status", "wrong_codes", "used"} for x in rows) and all(x["origin"] != "ai_live" for x in rows)
    p = next(x for x in rows if x["slot"] == 1)
    d = client.get(f"/api/admin/coding-problems/{p['problem_id']}/{p['version']}", headers=H).json()
    assert d["problem"]["title"] and d["answer_python"] and d["grading_cases"]["n"] == 100 and d["wrong_codes"] and all({"kind", "language", "code"} <= set(w) for w in d["wrong_codes"])
    before = conn.execute("SELECT count(*) FROM coding_submission").fetchone()[0]
    url = f"/api/admin/coding-problems/{p['problem_id']}/{p['version']}/practice"
    ok = client.post(url, headers=H, json={"lang": "python", "code": PR.get(p["problem_id"])["ref_python"], "grading": True}).json()
    assert ok["pass"] == ok["total"] == 100 and ok["wrong"] == []
    bad = client.post(url, headers=H, json={"lang": "python", "code": "print(0)", "grading": True}).json()
    assert bad["pass"] < 100 and 1 <= len(bad["wrong"]) <= 3 and set(bad["wrong"][0]) >= {"case_no", "verdict", "input", "expected", "output"}
    ex = client.post(url, headers=H, json={"lang": "python", "code": PR.get(p["problem_id"])["ref_python"], "grading": False}).json()
    assert 0 < ex["total"] <= 5 and ex["pass"] == ex["total"]                                                                     # 예제만
    assert conn.execute("SELECT count(*) FROM coding_submission").fetchone()[0] == before                                         # 기록되지 않는다
    assert client.post(url, headers=H, json={"lang": "ruby", "code": "x"}).status_code == 400
    assert client.get("/api/admin/coding-problems/nope/1", headers=H).status_code == 404
    assert client.get("/api/admin/coding-problems").status_code == 401


def test_test_login_speed_test_and_info_follow_the_screen_definition(client, conn, new_app):
    """CAN-003 시험 계정 바로 로그인(시험 모드에서만)·CAN-009 업로드 속도 점검(받은 바이트 수만, 저장 안 함)."""
    from fastapi.testclient import TestClient
    from interview_app.web.applicant import create_applicant_app
    rt = client.app.state.rt
    anon = TestClient(client.app)
    assert anon.get("/api/account/me").json()["logged_in"] is False
    assert anon.post("/api/test/login").json() == {"ok": True} and anon.get("/api/account/me").json()["logged_in"] is True            # 계정이 없으면 만든다
    assert anon.post("/api/test/login").json() == {"ok": True}                                                                      # 두 번째도 된다
    with TestClient(create_applicant_app(rt, test_mode=False)) as prod:
        assert prod.post("/api/test/login").status_code in (404, 405)                                                               # 운영에는 이 경로가 없다
    app, T = _open_exam(client, conn, new_app)
    n = S.get("exam.speed_test_bytes")
    assert client.get(f"/api/exam/{app}/info", headers=T).json()["speed_test_bytes"] == n
    r = client.post(f"/api/exam/{app}/speed-test", headers={**T, "Content-Type": "application/octet-stream"}, content=b"\0" * n)
    assert r.status_code == 200 and r.json() == {"received": n}
    big = client.post(f"/api/exam/{app}/speed-test", headers={**T, "Content-Type": "application/octet-stream"}, content=b"\0" * (S.get("exam.speed_test_max_bytes") + 1))
    assert big.status_code == 413
    assert client.post(f"/api/exam/{app}/speed-test", content=b"x").status_code == 401
    # CAN-011: 면접 안내 화면이 열리면 질문을 미리 만든다(start 는 다시 불러도 같은 질문)
    q1 = client.post(f"/api/interview/{app}/start", headers=T, json={"consent_api": True}).json()["question"]
    assert client.post(f"/api/interview/{app}/start", headers=T, json={"consent_api": True}).json()["question"] == q1


def test_posting_announce_date_coding_settings_lock_delete_and_language_limit(client, conn, new_app):
    """0039(ADM-020): 공고에 발표일(날짜만)·코딩 시간(기본 90분, 10~300)·코딩 언어(기본 둘 다)를 두고, 지원자가 생기면 코딩 설정은 잠긴다. 삭제는 초안·지원자 없음일 때만.
    응시 화면 정보와 제출·예제 실행은 공고가 허용한 언어만 받는다. 발표일은 응시 완료 화면에 쓰인다."""
    body = {"title": "코딩 설정 시험", "job_family": "BE", "career_level": "주니어", "min_relevant_months": 24, "max_relevant_months": 59, "required_langs": ["python"], "hrq_doc": "HRQ-BE-TKT", "topic": "TKT"}
    made = client.post("/api/admin/postings", headers=H, json=body)
    assert made.status_code == 200, made.text
    code = made.json()["posting_code"]
    d = client.get(f"/api/admin/posting-admin/{code}", headers=H).json()
    assert d["coding_minutes"] == 90 and d["coding_langs"] == ["python", "java"] and d["announce_on"] is None                  # 기본값
    assert client.put(f"/api/admin/postings/{code}", headers=H, json={"coding_minutes": 9}).json()["error"] == "CODING_MINUTES_INVALID"
    assert client.put(f"/api/admin/postings/{code}", headers=H, json={"coding_minutes": 301}).json()["error"] == "CODING_MINUTES_INVALID"
    assert client.put(f"/api/admin/postings/{code}", headers=H, json={"coding_langs": []}).json()["error"] == "CODING_LANGS_INVALID"
    assert client.put(f"/api/admin/postings/{code}", headers=H, json={"coding_langs": ["ruby"]}).json()["error"] == "CODING_LANGS_INVALID"
    assert client.put(f"/api/admin/postings/{code}", headers=H, json={"coding_minutes": 120, "coding_langs": ["python"], "announce_on": "2026-12-31"}).status_code == 200
    d = client.get(f"/api/admin/posting-admin/{code}", headers=H).json()
    assert d["coding_minutes"] == 120 and d["coding_langs"] == ["python"] and str(d["announce_on"]) == "2026-12-31"
    # 삭제: 초안·지원자 없음
    other = client.post("/api/admin/postings", headers=H, json=body).json()["posting_code"]
    assert client.delete(f"/api/admin/postings/{other}", headers=H).json() == {"deleted": True}
    assert client.get(f"/api/admin/posting-admin/{other}", headers=H).status_code == 404
    assert client.delete("/api/admin/postings/JP-NOPE", headers=H).status_code == 404
    assert client.delete(f"/api/admin/postings/{client.posting}", headers=H).status_code == 409                               # 게시된 공고·지원자 있음
    assert client.delete(f"/api/admin/postings/{code}").status_code == 401
    # 지원자가 생기면 코딩 설정은 잠긴다(발표일은 계속 고칠 수 있다)
    conn.execute("UPDATE job_postings SET status='open' WHERE posting_code=%s", (code,))
    app, T = _open_exam(client, conn, new_app, posting=code)
    r = client.put(f"/api/admin/postings/{code}", headers=H, json={"coding_minutes": 100})
    assert r.status_code == 409 and r.json()["error"] == "POSTING_LOCKED" and "coding_minutes" in client.get(f"/api/admin/posting-admin/{code}", headers=H).json()["locked_fields"]
    assert client.put(f"/api/admin/postings/{code}", headers=H, json={"announce_on": "2027-01-10"}).status_code == 200
    with __import__("pytest").raises(__import__("psycopg").errors.Error, match="POSTING_CODING_LOCKED"):                          # DB도 막는다
        conn.execute("UPDATE job_postings SET coding_langs='{java}' WHERE posting_code=%s", (code,))
    # 응시 화면: 공고 값과 언어 제한
    info = client.get(f"/api/exam/{app}/info", headers=T).json()
    assert info["coding_minutes"] == 120 and info["coding_langs"] == ["python"] and info["announce_on"] == "2027-01-10"
    ref = _model_answer(client, app, T, 1)
    assert client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 1, "lang": "java", "code": "class Main{}"}).status_code == 400   # 이 공고는 Python만
    bad = client.post(f"/api/exam/{app}/submit-stream", headers=T, json={"slot": 1, "lang": "java", "code": "class Main{}"})
    assert json.loads(bad.text.strip().splitlines()[-1])["error"] == "LANGUAGE_UNAVAILABLE"
    assert client.post(f"/api/exam/{app}/run", headers=T, json={"slot": 1, "lang": "python", "code": ref}).status_code == 200


def test_problem_retire_needs_a_reason_records_who_and_removes_it_from_assignment(client, conn):
    """0039(ADM-035): 문제 내리기는 사유 필수, 담당관 이메일·시각이 남고, 다시 내릴 수 없으며, 이후 배정에서 빠진다. 시험에 쓰인 판본도 내릴 수 있다."""
    rows = client.get("/api/admin/coding-problems", headers=H).json()
    used = next(x for x in rows if x["used"] > 0 and x["status"] == "approved") if any(x["used"] > 0 and x["status"] == "approved" for x in rows) else None
    p = used or next(x for x in rows if x["slot"] == 1 and x["status"] == "approved")
    url = f"/api/admin/coding-problems/{p['problem_id']}/{p['version']}/retire"
    assert client.post(url, headers=H, json={"reason": "   "}).status_code == 400
    assert client.post(url, json={"reason": "x"}).status_code == 401
    try:
        r = client.post(url, headers=H, json={"reason": "오답 코드 오류"})
        assert r.status_code == 200 and r.json() == {"retired": True}
        d = client.get(f"/api/admin/coding-problems/{p['problem_id']}/{p['version']}", headers=H).json()
        assert d["status"] == "retired" and d["retire_reason"] == "오답 코드 오류" and d["retired_by"] and d["retired_at"]
        assert client.post(url, headers=H, json={"reason": "또"}).status_code == 409                                              # 다시 내릴 수 없다
        assert client.get("/api/admin/coding-problems", headers=H).json()  # 목록에는 내린 기록이 남는다
        assert conn.execute("SELECT count(*) FROM coding_problem WHERE problem_id=%s AND version=%s AND status='approved'", (p["problem_id"], p["version"])).fetchone()[0] == 0   # 이후 배정(approved만)에서 빠진다
    finally:
        conn.execute("ALTER TABLE coding_problem DISABLE TRIGGER coding_problem_guard")                                           # 시험이 다른 시험을 깨지 않게 되돌린다
        conn.execute("UPDATE coding_problem SET status='approved', retired_at=NULL, retired_by=NULL, retire_reason=NULL WHERE problem_id=%s AND version=%s", (p["problem_id"], p["version"]))
        conn.execute("ALTER TABLE coding_problem ENABLE TRIGGER coding_problem_guard")


def test_rtc_offer_needs_the_invite_token_and_sends_no_video_without_affect_consent(client, conn, new_app):
    """WebRTC 연결 요청은 응시 토큰이 있어야 하고, 표정 분석 동의가 없으면 영상 트랙을 받지 않는다고(video=false) 답한다."""
    import asyncio
    from aiortc import RTCPeerConnection
    from aiortc.mediastreams import AudioStreamTrack
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    app = new_app("T01_kim", posting=client.posting)
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    tok = issue_invite(conn, app, "담당관A")
    client.post("/api/exam/open", json={"token": tok})

    async def offer():
        pc = RTCPeerConnection(); pc.addTrack(AudioStreamTrack())
        await pc.setLocalDescription(await pc.createOffer())
        sdp = {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
        await pc.close()
        return sdp
    body = asyncio.run(offer())
    assert client.post(f"/api/interview/{app}/rtc/offer", headers={"X-Invite-Token": "nope"}, json=body).status_code in (403, 409)
    r = client.post(f"/api/interview/{app}/rtc/offer", headers={"X-Invite-Token": tok}, json=body)
    assert r.status_code == 200 and r.json()["type"] == "answer" and r.json()["video"] is False and "m=audio" in r.json()["sdp"], r.text
    assert client.post(f"/api/interview/{app}/rtc/segment/start", headers={"X-Invite-Token": tok}).json() == {"ok": True}


def _form_from_fixture():
    import json
    from pathlib import Path
    from interview_app.s0 import resume_form as RF
    d = json.loads((Path(__file__).resolve().parents[1] / "db_lab" / "fixtures" / "T01_kim.json").read_text(encoding="utf-8"))
    return RF.form_from_raw(d, d["pii"])


def test_resume_can_be_typed_in_the_form_read_back_and_edited_by_the_applicant(client, conn):
    """지원서 양식 직접 입력(CAN-005): 양식으로 접수 → 저장된 내용을 양식으로 다시 읽음 → 고쳐 저장(행이 늘지 않음). 잘못된 입력은 막고 기존 접수본은 그대로. 남의 건은 못 본다."""
    form = _form_from_fixture()
    r1 = client.post("/api/apply/form", json={"posting_code": client.posting, "form": form, "consent_overseas": False})
    assert r1.status_code == 200 and not r1.json()["blocked"], r1.text
    app = r1.json()["application_id"]
    got = client.get(f"/api/account/applications/{app}/resume/form").json()
    assert got["editable"] is True and got["form"]["pii"]["name"] == form["pii"]["name"] and got["form"]["educations"][0]["school"] == form["educations"][0]["school"]
    assert len(got["form"]["skills"]) == len(form["skills"]) and set(got["form"]["essays"]) == {"지원동기", "기술수행경험", "입사후포부", "성격장단점"}
    assert conn.execute("SELECT months FROM resume_careers WHERE resume_id=(SELECT resume_id FROM resumes WHERE application_id=%s)", (app,)).fetchone()[0] == 36       # 기간에서 계산
    form["educations"][0]["school"] = "새로운대학교"
    form["careers"][0]["end_ym"] = "2026-02"                                                                    # 화면은 월 단위(YYYY-MM)로 보낸다
    r2 = client.put(f"/api/account/applications/{app}/resume/form", json={"form": form, "consent_overseas": False})
    assert r2.status_code == 200, r2.text
    new_app = r2.json()["application_id"]
    mine = client.get("/api/account/applications").json()["items"]
    assert len(mine) == 1 and mine[0]["application_id"] == new_app                                              # 같은 공고에 행이 늘지 않는다
    assert client.get(f"/api/account/applications/{new_app}/resume/form").json()["form"]["educations"][0]["school"] == "새로운대학교"
    bad = _form_from_fixture(); bad["pii"]["name"] = "  "                                                       # 필수 칸이 비면 막고 기존 접수본은 그대로
    rb = client.put(f"/api/account/applications/{new_app}/resume/form", json={"form": bad, "consent_overseas": False})
    assert rb.status_code == 422 and rb.json()["blocked"] and any(i["field"] == "pii.name" and i["code"] == "FIELD_REQUIRED" for i in rb.json()["issues"])
    assert client.get(f"/api/account/applications/{new_app}/resume/form").json()["form"]["pii"]["name"] == form["pii"]["name"]
    many = _form_from_fixture(); many["awards"] = [{"name": f"상{i}", "award_ym": "2026-01"} for i in range(S.get("resume_form.max_rows") + 1)]
    assert client.put(f"/api/account/applications/{new_app}/resume/form", json={"form": many}).json()["error"] == "FORM_TOO_MANY_ROWS"
    assert client.put(f"/api/account/applications/{new_app}/resume/form", json={"form": {**form, "pii": {**form["pii"], "gender": "기타"}}}).json()["error"] == "FORM_BAD_VALUE"
    stranger = TestClient(client.app)
    assert stranger.get(f"/api/account/applications/{new_app}/resume/form").status_code == 401
    em = f"form{time.time_ns()}@example.com"
    assert stranger.post("/api/account/signup", json={"email": em, "password": "Passw0rd!", "name": "남", "phone": "010-0000-0000", "agree": True}).status_code == 200
    assert stranger.post("/api/account/login", json={"email": em, "password": "Passw0rd!"}).status_code == 200
    assert stranger.get(f"/api/account/applications/{new_app}/resume/form").status_code == 404
    assert stranger.put(f"/api/account/applications/{new_app}/resume/form", json={"form": form}).status_code == 404
    client.post(f"/api/admin/screening/{new_app}/start", headers=H)                                             # 1차 평가가 시작되면 닫힌다
    closed = client.put(f"/api/account/applications/{new_app}/resume/form", json={"form": form, "consent_overseas": False})
    assert closed.status_code == 409 and closed.json()["error"] == "RESUME_EDIT_CLOSED"
    assert client.get(f"/api/account/applications/{new_app}/resume/form").json()["editable"] is False


def test_admin_names_maps_application_to_name_only_and_needs_staff(client):
    """담당관 화면이 번호 옆에 이름을 보이기 위한 조회: 이름만 내리고, 담당관이 아니면 거절한다."""
    form = _form_from_fixture()
    app = client.post("/api/apply/form", json={"posting_code": client.posting, "form": form, "consent_overseas": False}).json()["application_id"]
    ok = client.get("/api/admin/names", headers=H)
    assert ok.status_code == 200 and ok.json()["items"][str(app)] == form["pii"]["name"]
    assert "@" not in str(ok.json()) and "010" not in str(ok.json())                     # 이메일·전화번호는 내리지 않는다
    assert client.get("/api/admin/names").status_code in (401, 403)


def test_resume_form_apply_works_when_the_screen_omits_is_empty(client):
    """화면이 기술 행에 is_empty를 안 보내도 접수된다(적재 코드가 꼭 읽는 칸 — 예전엔 KeyError로 500)."""
    form = _form_from_fixture()
    for s in form["skills"]:
        s.pop("is_empty", None)
    r = client.post("/api/apply/form", json={"posting_code": client.posting, "form": form, "consent_overseas": False})
    assert r.status_code == 200, r.text


def test_resume_form_apply_needs_an_open_posting_blocks_duplicates_and_pdf_prefill_rejects_non_pdf(client):
    form = _form_from_fixture()
    assert client.post("/api/apply/form", json={"posting_code": "JP-NOPE", "form": form}).json()["error"] == "POSTING_NOT_OPEN"
    ok = client.post("/api/apply/form", json={"posting_code": client.posting, "form": form, "consent_overseas": False})
    assert ok.status_code == 200, ok.text
    dup = client.post("/api/apply/form", json={"posting_code": client.posting, "form": form, "consent_overseas": False})
    assert dup.status_code == 409 and dup.json()["error"] == "DUPLICATE_APPLICATION"                            # 같은 공고는 한 번만
    pf = client.post("/api/resume/extract", files={"file": ("a.pdf", b"not a pdf", "application/pdf")})
    assert pf.status_code == 422 and pf.json()["error"] == "EXTRACT_NOT_PDF"                                    # PDF가 아니면 읽지 않는다(저장 없음)


def test_resume_extract_returns_a_form_without_saving(client, conn):
    """PDF → 양식 채우기는 저장하지 않는다: 지원 건·이력서 행이 늘지 않고, 돌려주는 양식에는 이력서 칸만 있다."""
    before = conn.execute("SELECT (SELECT count(*) FROM applications), (SELECT count(*) FROM resumes)").fetchone()
    r = client.post("/api/resume/extract", files={"file": (PDF.name, PDF.read_bytes(), "application/pdf")})
    assert r.status_code == 200, r.text
    f = r.json()["form"]
    assert set(f) - {"headline_lines"} == {"headline", "pii", "educations", "awards", "careers", "certs", "trainings", "skills", "projects", "essays"} and f["pii"].get("name")
    assert len(f["headline_lines"]) == 3 and f["headline"] == " ".join(f["headline_lines"])                      # 머리말 3줄은 PDF 글에서 직접 읽은 값
    assert conn.execute("SELECT (SELECT count(*) FROM applications), (SELECT count(*) FROM resumes)").fetchone() == before


def _clear_redis_exam_keys(app, slots=(1, 2, 3)):
    """시험 DB는 세션마다 새로 만들어져 지원 번호가 재사용된다. 이전 실행이 Redis에 남긴 초안·타이머 키(TTL 몇 시간)를 먼저 지운다(운영에서는 지원 번호가 유일해 겹치지 않는다)."""
    from interview_app import redis_store as RS
    r = RS.client(S)
    if r is not None:
        pre = S.get("redis.key_prefix")
        r.delete(f"{pre}timer:{app}", *[f"{pre}draft:{app}:{n}" for n in slots])


def test_coding_draft_survives_closing_the_tab_via_server_side_draft(client, conn, new_app):
    """작성 중인 코드는 탭(sessionStorage)이 아니라 서버에도 임시 보관된다 — 실수로 창을 닫았다 다시 들어와도 복구. 다른 사람 링크·잘못된 문항·너무 긴 코드는 막는다."""
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    app = new_app("T01_kim", posting=client.posting)
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    tok = issue_invite(conn, app, "담당관A")
    client.post("/api/exam/open", json={"token": tok})
    h = {"X-Invite-Token": tok}
    _clear_redis_exam_keys(app)
    assert client.get(f"/api/exam/{app}/draft/1", headers=h).json()["code"] is None                         # 처음에는 비어 있다
    body = {"code": "def solve():\n    return 42\n", "lang": "python", "note": "먼저 단순하게 풀었다"}
    assert client.put(f"/api/exam/{app}/draft/1", headers=h, json=body).json() == {"saved": True}
    got = client.get(f"/api/exam/{app}/draft/1", headers=h).json()                                           # 탭을 닫고 다시 들어온 뒤의 조회
    assert got == body and client.get(f"/api/exam/{app}/draft/2", headers=h).json()["code"] is None          # 문항별로 따로
    assert client.put(f"/api/exam/{app}/draft/1", headers={"X-Invite-Token": "wrong"}, json=body).status_code == 403
    assert client.put(f"/api/exam/{app}/draft/4", headers=h, json=body).status_code == 404
    big = {"code": "x" * 20001, "lang": "python", "note": ""}
    assert client.put(f"/api/exam/{app}/draft/1", headers=h, json=big).status_code == 413
    assert client.get(f"/api/exam/{app}/draft/1", headers=h).json() == body                                  # 거절된 쓰기는 기존 초안을 지우지 않는다


def test_coding_timer_is_kept_by_the_server_so_reopening_does_not_restart_it(client, conn, new_app):
    """창을 닫았다 다시 들어와도 시험 시간이 처음부터 다시 시작되지 않는다: 시작 시각은 처음 한 번만 서버에 기록된다. 링크가 다르면 접근할 수 없다."""
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    app = new_app("T01_kim", posting=client.posting)
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    tok = issue_invite(conn, app, "담당관A")
    client.post("/api/exam/open", json={"token": tok})
    h = {"X-Invite-Token": tok}
    _clear_redis_exam_keys(app)
    assert client.get(f"/api/exam/{app}/timer", headers=h).json()["start_ms"] is None                       # 아직 시작 전
    first = client.post(f"/api/exam/{app}/timer/start", headers=h).json()
    assert first["start_ms"] and first["paused_ms"] == 0 and first["pause_ms"] is None and first["now_ms"] >= first["start_ms"]
    again = client.post(f"/api/exam/{app}/timer/start", headers=h).json()                                    # 탭을 닫았다 다시 들어와서 시작을 눌러도
    assert again["start_ms"] == first["start_ms"]                                                           # 시작 시각은 그대로
    assert client.get(f"/api/exam/{app}/timer", headers=h).json()["start_ms"] == first["start_ms"]
    assert client.post(f"/api/exam/{app}/timer/start", headers={"X-Invite-Token": "wrong"}).status_code == 403


def test_model_answer_tier_mapping_and_routing_never_sends_unknown_or_tier12_outside(client, conn, new_app):
    """모범 답안은 문항의 보안 등급이 정한 경로로만 간다: tier 1·2·모름 → 온프레미스, 공개(0·3) → 외부 가능. 등급을 모르는 문항(번호가 없거나 기록이 없음)은 가장 엄격하게."""
    from interview_app.web.applicant import answer_tier
    assert answer_tier(1) == 1 and answer_tier(2) == 2 and answer_tier(3) == 3 and answer_tier(0) == 3 and answer_tier(None) == 1
    from interview_app.llm.providers import FakeProvider
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    app = new_app("T01_kim", posting=client.posting)
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    tok = issue_invite(conn, app, "담당관A")
    client.post("/api/exam/open", json={"token": tok})
    router = client.app.state.rt.router
    saved = (router.onprem, router.external)
    ext = FakeProvider(['{"answer": "외부 모델 답"}'], name="anthropic", model="x", is_onprem=False)
    onp = FakeProvider(['{"answer": "온프레미스 답"}'], name="ollama", model="x", is_onprem=True)
    try:
        router.onprem, router.external = onp, ext
        r = client.post(f"/api/test/interview-answer/{app}", headers={"X-Invite-Token": tok}, json={"question": "q", "situation": "s", "item": 5})   # 그 문항 기록이 없다 = 등급을 모른다
        assert r.status_code == 200 and r.json()["text"] == "온프레미스 답" and not ext.calls and "모범 답안" in onp.calls[0]    # 외부로는 한 번도 안 갔다
        assert "6~9문장" in onp.calls[0] and "상황: s" in onp.calls[0] and "질문: q" in onp.calls[0]                                # 더 구체적으로 쓰게 하는 지시
    finally:
        router.onprem, router.external = saved


def test_test_mode_creates_test_applicant_and_mails_the_exam_link_only_to_the_fixed_address(client, conn, monkeypatch):
    """시험 모드 '시험용 응시자 만들기': 계정 없이 지원자1·2를 만들어 평가·합격을 거쳐 응시 링크를 고정된 시험 주소로만 메일 발송한다. 주소가 없거나 마감 공고면 거절."""
    import time as _t

    class FakeMailer:
        backend = "smtp"

        def __init__(self):
            self.sent = []

        def send(self, to, subject, body):
            self.sent.append((to, subject, body))
            return "sent"

    mailer = FakeMailer()
    client.app.state.rt.mailer = mailer
    try:
        monkeypatch.delenv("TEST_MAIL_TO", raising=False)
        assert client.get("/api/admin/test/applicants/config", headers=H).json() == {"ready": False, "mail_to": ""}
        r0 = client.post("/api/admin/test/applicants", headers=H, json={"n": 1, "posting_code": client.posting})
        assert r0.status_code == 409 and "TEST_MAIL_TO" in r0.json()["detail"]                                   # 주소 설정이 없으면 만들지 않는다
        monkeypatch.setenv("TEST_MAIL_TO", "tester@example.com")
        cfg = client.get("/api/admin/test/applicants/config", headers=H).json()
        assert cfg == {"ready": True, "mail_to": "t***@example.com"}                                              # 화면에는 가려서 보인다
        assert client.post("/api/admin/test/applicants", headers=H, json={"n": 3, "posting_code": client.posting}).status_code == 422
        assert client.post("/api/admin/test/applicants", headers=H, json={"n": 1, "posting_code": "JP-NOPE"}).status_code == 404
        assert client.get("/api/admin/test/applicants/config").status_code in (401, 403)                           # 담당관만
        job = client.post("/api/admin/test/applicants", headers=H, json={"n": 2, "posting_code": client.posting}).json()["job"]
        for _ in range(240):                                                                                       # 평가까지 도는 작업이라 기다린다
            j = client.get(f"/api/admin/test/applicants/{job}", headers=H).json()
            if j["done"]:
                break
            _t.sleep(0.5)
        assert j["done"] and not j["error"], j
        res = j["result"]
        assert res["name"] == "지원자2" and res["mail"]["status"] == "sent" and "#/exam?token=" in res["link"]
        row = conn.execute("""SELECT a.status, p.name, p.email FROM applications a JOIN candidate_pii p USING (candidate_id) WHERE a.application_id=%s""", (res["application_id"],)).fetchone()
        assert row == ("invite_sent", "지원자2", "tester@example.com")                                              # 상태는 그래프·발송 경로가 바꿨다(링크 발송 후 invite_sent)
        assert [m[0] for m in mailer.sent] == ["tester@example.com"] and res["link"] in mailer.sent[0][2]         # 고정된 주소로만, 본문에 링크
        dec = conn.execute("SELECT decision, decided_by, reason FROM screening_decisions WHERE application_id=%s", (res["application_id"],)).fetchone()
        assert dec[0] == "pass" and dec[1] == "담당관A" and "시험용" in dec[2]                                          # 결정자는 호출한 담당관, 사유에 시험용 표시
    finally:
        client.app.state.rt.mailer = None


def test_public_postings_carry_card_info_but_no_evaluation_content(client):
    """채용 홈 공고 카드: 모집 인원·발표일·필수/우대 요건 제목을 준다. 점수·판정·평가 근거는 내리지 않는다(지원자 화면 규칙)."""
    items = client.get("/api/postings", params={"all": 1}).json()["items"]
    mine = next(i for i in items if i["posting_code"] == client.posting)
    assert {"headcount", "announce_on", "exam_from", "req_titles", "pref_titles", "phase", "title", "level"} <= set(mine)
    assert mine["req_titles"] is None or all(isinstance(x, str) and "HRQ-" not in x for x in mine["req_titles"])      # 제목만(요건 ID·판정 없음)
    assert not any(k in str(mine).lower() for k in ("score", "conclusion", "label", "evidence"))


def test_pdf_header_lines_are_read_from_the_pdf_text_not_from_the_model():
    """머리말(지원 직무·소개 첫 줄·둘째 줄)은 PDF 글에서 직접 읽는다 — 모델이 한 줄로 합치며 첫 줄만 남기던 문제. 양식이 다르거나 PDF가 아니면 빈 목록."""
    from pathlib import Path
    from interview_app.s0 import pdf_extract
    root = Path(__file__).resolve().parents[1]
    got = pdf_extract.header_lines((root / "이력서_김도윤_v0.3_수정본.pdf").read_bytes())
    assert got == ["Python 백엔드 개발자 지원", "근거를 기록하고 테스트로 검증하는 개발자입니다.", "안정적인 데이터 처리와 팀의 문제 해결에 기여하겠습니다."]
    assert pdf_extract.header_lines((root / "화면정의서_6.1_TRD.pdf").read_bytes()) == []                    # '이력서' 양식이 아니면 쓰지 않는다
    assert pdf_extract.header_lines(b"not a pdf") == []


def test_pdf_header_lines_join_a_long_sentence_that_the_pdf_wrapped():
    """긴 소개 문장이 PDF에서 줄바꿈돼도 한 줄로 읽는다. 짧은 직무 줄('…지원')과 마침표로 끝난 줄은 그대로 둔다."""
    from interview_app.s0.pdf_extract import merge_wrapped
    assert merge_wrapped(["Python 백엔드 개발자 지원", "근거를 기록하고 테스트로 검증하는 개발자입니다.", "안정적인 데이터 처리에 기여하겠습니다."]) ==         ["Python 백엔드 개발자 지원", "근거를 기록하고 테스트로 검증하는 개발자입니다.", "안정적인 데이터 처리에 기여하겠습니다."]
    long1 = "드론 비행 제어 소프트웨어의 상태 머신·통신 단절 대응·시뮬레이터 시험 체계를 설계해"
    assert merge_wrapped([long1, "온 시니어 임베디드 개발자입니다."]) == [long1 + " 온 시니어 임베디드 개발자입니다."]
    assert merge_wrapped(["드론 기체 소프트웨어 개발자 지원", "첫 문장입니다."]) == ["드론 기체 소프트웨어 개발자 지원", "첫 문장입니다."]          # 짧은 줄 뒤는 잇지 않는다


def test_sample_answer_unwraps_json_and_rejects_system_echo():
    """시험용 예시 답변: 온프레미스 호출이 JSON을 강제해서 껍데기({"content": ...})가 붙거나 시스템 문구를 되풀이한 응답이 답변으로 저장되던 문제."""
    from interview_app.web.applicant import clean_sample_answer as c
    assert c('{"answer": "트랜잭션으로 묶었습니다."}') == "트랜잭션으로 묶었습니다."
    assert c('{"content": "먼저 로그를 확인했습니다."}') == "먼저 로그를 확인했습니다."            # 화면에서 실제로 보이던 모양
    assert c("그냥 글로 답했습니다.") == "그냥 글로 답했습니다."                                   # JSON이 아니면 그대로
    assert c('"따옴표로 감싼 글"') == "따옴표로 감싼 글"
    assert c('{"role": "system", "content": "You are a helpful assistant."}') is None          # 9번 문항에 저장되던 시스템 문구 되풀이
    assert c('{"answer": ""}') is None and c("") is None and c("   ") is None and c('{"x": 1}') is None and c('["a"]') is None


def test_tts_proxy_returns_wav_from_the_local_server_and_falls_back_with_503(client, conn, new_app, monkeypatch):
    """면접관 음성(MeloTTS 서버)은 응시 링크 토큰으로만, 서버가 안 되면 503(화면은 브라우저 음성으로 돌아간다). 음성은 저장하지 않는다."""
    import httpx
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite
    from interview_app.s0.schemas import HrDecision
    app = new_app("T01_kim", posting=client.posting)
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    tok = issue_invite(conn, app, "담당관A")
    assert client.post("/api/exam/open", json={"token": tok}).status_code == 200
    seen = {}

    class Resp:
        content = b"RIFF....WAVEfake"

        def raise_for_status(self):
            return None

    def fake_post(url, json=None, timeout=None):
        seen["url"], seen["json"] = url, json
        return Resp()
    monkeypatch.setattr(httpx, "post", fake_post)
    H = {"X-Invite-Token": tok}
    r = client.post(f"/api/exam/{app}/tts", headers=H, json={"text": "팀원과 의견이 갈렸던 경험을 들려주세요."})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content.startswith(b"RIFF") and seen["url"].endswith("/synthesize")
    assert client.post(f"/api/exam/{app}/tts", headers={"X-Invite-Token": "nope"}, json={"text": "안녕"}).status_code == 403       # 토큰이 맞지 않으면 거절
    assert client.post(f"/api/exam/{app}/tts", headers=H, json={"text": "가" * 5000}).status_code == 400                           # 길이 상한(설정)

    def boom(*a, **k):
        raise httpx.ConnectError("서버 꺼짐")
    monkeypatch.setattr(httpx, "post", boom)
    assert client.post(f"/api/exam/{app}/tts", headers=H, json={"text": "안녕하세요"}).status_code == 503
