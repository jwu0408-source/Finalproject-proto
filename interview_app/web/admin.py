"""관리자(담당관) 사이트 (FastAPI). 1차 서류 결정 ⏸ · 응시 안내 발송 · 종합 평가 · 공고 순위 · 최종 결정 ⏸. 지원자 기능은 이 앱에 없다(applicant.py가 따로 가진다).

- 담당관 결정(⏸ 두 곳)은 재개 엔드포인트 하나씩으로만 들어온다: POST /api/screening/{app}/decision, POST /api/postings/{code}/decision.
- 담당관 화면은 뷰(v_final_ranking·v_final_report_display·v_screening_display)를 그대로 낸다.
- 담당관 API는 X-Staff 헤더(결정자 이름)가 있어야 한다. 실제 로그인·권한은 아직 없다(OPEN-E8).
- 응시 안내 링크는 지원자 사이트 주소(applicant_url) 기준으로 만든다. 토큰은 한 번만 나가고 로그에 남기지 않는다.
- 라우터는 상대 경로로 정의한다. 이 사이트는 "/api" 아래에 붙인다(합친 앱은 옛 주소 "/api/admin"에도 붙여 호환을 둔다).
"""
from __future__ import annotations

import os
import secrets
import threading
from datetime import date, datetime
from urllib.parse import unquote

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from interview_app import inquiries as INQ
from interview_app import postings as PS
from interview_app.pipeline import Pipeline
from interview_app.runtime import Runtime
from interview_app.s0.invite import InviteError
from interview_app import mailer as MAIL
from interview_app.batch import jobs as BJ
from interview_app.device_check import text_mode_allowed
from interview_app.web import test_applicants as TA
from interview_app.web import staff_auth as SA
from interview_app.web.common import clean, install_common


class Decision(BaseModel):
    decision: str
    reason: str
    evaluation_id: int | None = None


class FinalDecision(BaseModel):
    decision: str
    reason: str
    report_id: int


class TestApplicantIn(BaseModel):
    n: int
    posting_code: str


class Close(BaseModel):
    reason: str | None = None


def staff(request: Request, x_staff: str = Header(default="")) -> str:
    """로그인한 담당관의 이메일(결정자 기록에 들어간다). 세션 쿠키(ad_session)로 확인한다(DB 0038). 개발 전용으로 설정 staff.dev_header_login 또는 환경변수
    STAFF_DEV_HEADER=1 이 켜져 있을 때만 X-Staff 헤더(이름, 퍼센트 인코딩)도 받는다 — 운영에서는 꺼 둔다."""
    rt = request.app.state.rt
    with rt.connect() as c:
        who = SA.staff_for(c, request.cookies.get(SA.COOKIE))
    if who:
        return who["email"]
    name = unquote(x_staff).strip()
    if name and (rt.settings.get("staff.dev_header_login") or os.environ.get("STAFF_DEV_HEADER") == "1"):
        return name
    raise HTTPException(401, "로그인이 필요합니다")


class PracticeIn(BaseModel):
    lang: str
    code: str
    grading: bool = False


class StaffLoginIn(BaseModel):
    email: str
    password: str


def topic_codes(P: Pipeline) -> list[str]:
    """허용된 제품 코드 = job_postings.topic CHECK 목록(코드·화면에 적지 않고 DB에서 읽는다)."""
    with P.rt.connect() as c:
        return PS.topic_codes(c)


class PostingIn(BaseModel):
    title: str
    job_family: str
    career_level: str
    min_relevant_months: int
    max_relevant_months: int | None = None
    required_langs: list[str]
    hrq_doc: str
    topic: str | None = None
    headcount: int | None = None
    headcount_note: str | None = None
    apply_until: datetime | None = None
    close_at: datetime | None = None
    exam_from: datetime | None = None
    opens_at: date | None = None
    announce_on: date | None = None
    coding_minutes: int | None = None
    coding_langs: list[str] | None = None


class ExtendIn(BaseModel):
    close_at: datetime
    reason: str


class PostingPatch(BaseModel):
    title: str | None = None
    job_family: str | None = None
    career_level: str | None = None
    min_relevant_months: int | None = None
    max_relevant_months: int | None = None
    required_langs: list[str] | None = None
    hrq_doc: str | None = None
    topic: str | None = None
    headcount: int | None = None
    headcount_note: str | None = None
    apply_until: datetime | None = None
    close_at: datetime | None = None
    exam_from: datetime | None = None
    opens_at: date | None = None
    announce_on: date | None = None
    coding_minutes: int | None = None
    coding_langs: list[str] | None = None


class RetireIn(BaseModel):
    reason: str


def _posting_error(e: PS.PostingError) -> JSONResponse:
    status = 409 if e.code in ("POSTING_NOT_READY", "POSTING_LOCKED", "POSTING_NOT_DELETABLE", "POSTING_CLOSED", "NOT_DRAFT", "CODE_CONFLICT") else (404 if e.code == "POSTING_NOT_FOUND" else 400)
    return JSONResponse({"error": e.code, "detail": e.message, "reasons": e.reasons}, status_code=status)


def admin_router(P: Pipeline, test_mode: bool = False) -> APIRouter:
    r = APIRouter()

    def mailer() -> MAIL.Mailer:
        return P.rt.mailer or MAIL.Mailer(P.rt.settings)

    # ── 담당관 로그인 (E-02, 회사 내부 아이디·비밀번호: 이메일 …@….com) ──
    @r.post("/auth/login")
    def staff_login(b: StaffLoginIn, request: Request, response: Response):
        try:
            with P.rt.connect() as c:
                token, expires = SA.login(c, P.rt.settings, email=b.email, password=b.password)
        except SA.StaffError as e:
            return JSONResponse({"error": e.code, "detail": e.message}, status_code=429 if e.code == "LOGIN_LOCKED" else 401)
        response.set_cookie(SA.COOKIE, token, httponly=True, samesite="lax", secure=request.url.scheme == "https", expires=expires, path="/")
        return {"ok": True}

    if test_mode:                                                   # 시험 모드에서만 열린다(운영에서는 이 경로 자체가 없다). 계정은 환경변수(.env)의 STAFF_DEV_EMAIL·STAFF_DEV_PASSWORD
        @r.post("/auth/dev-login")
        def staff_dev_login(request: Request, response: Response):
            email, pw = os.environ.get("STAFF_DEV_EMAIL", ""), os.environ.get("STAFF_DEV_PASSWORD", "")
            if not email or not pw:
                return JSONResponse({"error": "DEV_LOGIN_NOT_SET", "detail": "시험 계정이 설정되지 않았습니다(.env 의 STAFF_DEV_EMAIL·STAFF_DEV_PASSWORD)"}, status_code=409)
            try:
                with P.rt.connect() as c:
                    token, expires = SA.login(c, P.rt.settings, email=email, password=pw)
            except SA.StaffError as e:
                return JSONResponse({"error": e.code, "detail": e.message}, status_code=429 if e.code == "LOGIN_LOCKED" else 401)
            response.set_cookie(SA.COOKIE, token, httponly=True, samesite="lax", secure=request.url.scheme == "https", expires=expires, path="/")
            return {"ok": True}

    if test_mode:                                                   # 시험 모드에서만 열린다. 계정을 만들지 않고 응시 링크만 시험 메일 주소로 보낸다
        jobs = TA.Jobs()

        def test_mail_to() -> str:                                   # 받는 주소는 서버 설정(.env TEST_MAIL_TO)에 고정한다 — 화면에서 임의 주소를 받지 않는다
            return os.environ.get("TEST_MAIL_TO", "").strip()

        def run_test_applicant(jid: str, n: int, posting_code: str, fam: str, to: str, who: str, base: str) -> None:
            name = f"지원자{n}"
            try:
                jobs.set(jid, step="apply", message=f"{name} 지원서를 만드는 중")
                code = f"TST{n}_{secrets.token_hex(3)}"
                out = P.apply(TA.build_resume(fam, code, posting_code, name, to), consent_overseas=True)
                if out["blocked"]:
                    raise RuntimeError("지원서 검증에 걸렸습니다: " + "; ".join(str(i.get("code") or i) for i in out["issues"])[:150])
                app_id = out["application_id"]
                jobs.set(jid, step="screen", message="AI 1차 평가 중입니다 (1~2분 걸립니다)", application_id=app_id)
                P.start_screening(app_id)
                with P.rt.connect() as c:
                    ev = c.execute("SELECT evaluation_id FROM screening_evaluations WHERE application_id=%s ORDER BY evaluation_id DESC LIMIT 1", (app_id,)).fetchone()
                if not ev:
                    raise RuntimeError("AI 평가 기록이 없습니다")
                jobs.set(jid, step="decide", message="합격을 기록하는 중 (시험용 자동 합격)")
                res = P.decide_screening(app_id, "pass", who, "시험용 자동 합격(이메일 시험)", ev[0])           # 사람 결정 자리: 시험 모드에서 담당관 이름으로 기록한다
                if res.get("hr_outcome") != "pass":
                    raise RuntimeError("합격이 반영되지 않았습니다: " + ", ".join(res.get("flags", [])[-3:]))
                jobs.set(jid, step="mail", message="응시 링크를 만들고 메일을 보내는 중")
                out2 = send_invite_mail(app_id, who, base)
                jobs.set(jid, step="done", done=True, message="완료", result={"application_id": app_id, "name": name, "mail": out2["mail"], "link": out2["link"]})
            except Exception as e:                                   # noqa: BLE001  화면에 실패 이유를 알려 준다
                jobs.set(jid, step="error", done=True, error=f"{type(e).__name__}: {str(e)[:200]}", message="실패")

        @r.get("/test/applicants/config")
        def test_applicants_config(_: str = Depends(staff)):
            to = test_mail_to()
            masked = (to.split("@")[0][:1] + "***@" + to.split("@", 1)[1]) if "@" in to else ""
            return {"ready": bool(masked), "mail_to": masked}

        @r.post("/test/applicants")
        def test_applicants_create(b: TestApplicantIn, request: Request, who: str = Depends(staff)):
            to = test_mail_to()
            if not to:
                raise HTTPException(409, "시험 메일 주소가 설정되지 않았습니다(.env 의 TEST_MAIL_TO)")
            if b.n not in (1, 2):
                raise HTTPException(422, "지원자1 또는 지원자2만 만들 수 있습니다")
            with P.rt.connect() as c:
                row = c.execute("SELECT job_family, status, posting_closed(posting_code, now()) FROM job_postings WHERE posting_code=%s", (b.posting_code,)).fetchone()
            if row is None:
                raise HTTPException(404, "공고를 찾을 수 없습니다")
            if row[1] != "open" or row[2]:
                raise HTTPException(409, "접수 중인 공고에서만 만들 수 있습니다(마감되었거나 게시 전입니다)")
            base = (getattr(request.app.state, "applicant_url", "") or str(request.base_url)).rstrip("/")
            jid = jobs.create(n=b.n, posting_code=b.posting_code)
            threading.Thread(target=run_test_applicant, args=(jid, b.n, b.posting_code, row[0], to, who, base), daemon=True).start()
            return {"job": jid}

        @r.get("/test/applicants/{jid}")
        def test_applicants_job(jid: str, _: str = Depends(staff)):
            j = jobs.get(jid)
            if j is None:
                raise HTTPException(404, "작업을 찾을 수 없습니다")
            return {k: j.get(k) for k in ("step", "message", "done", "error", "result", "application_id", "n", "posting_code")}

    @r.post("/auth/logout")
    def staff_logout(request: Request, response: Response):
        with P.rt.connect() as c:
            SA.logout(c, request.cookies.get(SA.COOKIE))
        response.delete_cookie(SA.COOKIE, path="/")
        return {"ok": True}

    @r.get("/auth/me")
    def staff_me(request: Request):
        with P.rt.connect() as c:
            who = SA.staff_for(c, request.cookies.get(SA.COOKIE))
        return {"logged_in": bool(who), "email": who and who["email"], "name": who and who["name"]}

    @r.get("/policy")
    def policy(_: str = Depends(staff)):
        """화면이 쓰는 정책 값: 보류 자동 불합격 일수(hiring_policy), 허용 제품 코드(CHECK 목록), 추천 기준 gate. 화면·코드에 값을 적지 않는다."""
        hp = P.view("SELECT hold_days, device_tries, invite_days, gate_tech, preliminary_top FROM hiring_policy WHERE id=1")[0]
        gates = P.view("SELECT grade, min_q3 FROM gate_coding_by_grade ORDER BY grade")
        return {**{k: (float(v) if hasattr(v, "quantize") else v) for k, v in hp.items()}, "topics": topic_codes(P),
                "gate_coding": [{"grade": g["grade"], "min_q3": float(g["min_q3"])} for g in gates]}

    # ── 공고 만들기·게시 (ADM-020): 공고를 만드는 함수는 interview_app.postings.create_posting 하나 ──
    @r.get("/posting-options")
    def posting_options(_: str = Depends(staff)):
        """공고 양식의 선택지. 값 목록은 DB CHECK·코퍼스에서 읽는다(HRQ는 기존 문서 선택만)."""
        with P.rt.connect() as c:
            av = PS.allowed_values(c)
            fams = [{"code": a, "name": b} for a, b in c.execute("SELECT code, name FROM job_families ORDER BY code")]
            return {**av, "job_families": fams, "hrq_docs": PS.hrq_docs(c)}

    @r.get("/posting-admin")
    def posting_admin(_: str = Depends(staff)):
        return P.view("""SELECT p.posting_code, p.title, p.status, p.source, p.job_family, p.career_level, p.topic, p.hrq_doc, p.headcount, p.apply_until, p.close_at,
                                p.exam_from, p.closed_at, (SELECT count(*) FROM applications a WHERE a.posting_code = p.posting_code) AS applicants
                         FROM job_postings p ORDER BY p.posting_code""")

    @r.get("/posting-admin/{code}")
    def posting_detail(code: str, _: str = Depends(staff)):
        rows = P.view("""SELECT p.*, (SELECT count(*) FROM applications a WHERE a.posting_code = p.posting_code) AS applicants FROM job_postings p WHERE p.posting_code=%s""", (code,))
        if not rows:
            raise HTTPException(404, "공고가 없습니다")
        with P.rt.connect() as c:
            reasons = PS.readiness(c, code) if rows[0]["status"] == "draft" else []
        return {**{k: v for k, v in rows[0].items()}, "not_ready_reasons": reasons, "locked_fields": list(PS.LOCKED_AFTER_APPLICANTS) if rows[0]["applicants"] else []}

    @r.post("/postings")
    def create_posting(b: PostingIn, who: str = Depends(staff)):
        """관리자 화면 → create_posting(source='manual'). source는 이 엔드포인트가 정하고 화면이 보내지 않는다."""
        try:
            with P.rt.connect() as c:
                code = PS.create_posting(c, source="manual", **b.model_dump())
        except PS.PostingError as e:
            return _posting_error(e)
        return {"posting_code": code, "status": "draft"}

    @r.put("/postings/{code}")
    def update_posting(code: str, b: PostingPatch, _: str = Depends(staff)):
        try:
            with P.rt.connect() as c:
                PS.update_posting(c, code, **b.model_dump(exclude_unset=True))
        except PS.PostingError as e:
            return _posting_error(e)
        return {"ok": True}

    @r.delete("/postings/{code}")
    def delete_posting(code: str, _: str = Depends(staff)):
        try:
            with P.rt.connect() as c:
                PS.delete_posting(c, code)
        except PS.PostingError as e:
            return _posting_error(e)
        return {"deleted": True}

    @r.post("/postings/{code}/publish")
    def publish_posting(code: str, _: str = Depends(staff)):
        """draft → open. 게시 전 검사에서 막히면 409 + 이유 목록(화면이 그대로 보여 준다)."""
        try:
            with P.rt.connect() as c:
                PS.publish_posting(c, code)
        except PS.PostingError as e:
            return _posting_error(e)
        return {"posting_code": code, "status": "open"}

    @r.post("/postings/{code}/extend")
    def extend_window(code: str, b: ExtendIn, who: str = Depends(staff)):
        """응시 기간 끝(전형 마감 close_at) 연장. 늘리는 것만 되고, 사유가 필수이며, exam_window_log 에 기록된다(DB 0035 extend_close_at)."""
        import psycopg
        try:
            with P.rt.connect() as c:
                c.execute("SELECT extend_close_at(%s, %s, %s, %s)", (code, b.close_at, who, b.reason))
                c.commit()
        except psycopg.errors.Error as e:
            msg = str(e).splitlines()[0]
            err = next((k for k in ("EXAM_WINDOW_EXTEND_ONLY", "EXAM_WINDOW_CLOSED", "EXAM_WINDOW_NO_CLOSE_AT", "EXAM_WINDOW_LOG_REQUIRED") if k in msg), None)
            if err is None and isinstance(e, psycopg.errors.CheckViolation):
                con = getattr(e.diag, "constraint_name", "") or ""
                if "reason" in con or "changed_by" in con:
                    err, msg = "REASON_REQUIRED", "연장 사유를 입력해 주세요"
                elif getattr(e.diag, "table_name", "") == "exam_window_log":                     # new_close_at > old_close_at (연장만)
                    err, msg = "EXAM_WINDOW_EXTEND_ONLY", "응시 기간 끝은 늘리는 것만 할 수 있습니다"
            return JSONResponse({"error": err or "DB_REJECTED", "detail": msg.split(": ", 1)[-1]}, status_code=400 if err in (None, "REASON_REQUIRED") else 409)
        return {"ok": True}

    @r.get("/postings/{code}/extensions")
    def extensions(code: str, _: str = Depends(staff)):
        return P.view("SELECT old_close_at, new_close_at, changed_by, reason, at FROM exam_window_log WHERE posting_code=%s ORDER BY log_id", (code,))

    # ── 문의 (지원자 문의하기) ──
    @r.get("/inquiries")
    def inquiries(open_only: bool = True, _: str = Depends(staff)):
        with P.rt.connect() as c:
            return INQ.list_inquiries(c, open_only=open_only)

    @r.post("/inquiries/{inquiry_id}/answered")
    def inquiry_answered(inquiry_id: int, who: str = Depends(staff)):
        """'처리 완료' 표시만 한다(상태·점수 영향 없음). 이미 처리된 건은 409."""
        with P.rt.connect() as c:
            if not INQ.mark_answered(c, inquiry_id, who):
                return JSONResponse({"error": "ALREADY_ANSWERED_OR_MISSING", "detail": "없는 문의이거나 이미 처리되었습니다"}, status_code=409)
        return {"ok": True}

    # ── 읽기 목록 (ADM-030·040·034·033) ──
    @r.get("/applicants")
    def applicants(posting_code: str, _: str = Depends(staff)):
        """지원자 현황: 단계·1차 결과·코딩 환산·면접 점수. 성별·나이는 담당자만 본다."""
        return P.view("""SELECT a.application_id, row_number() OVER (ORDER BY a.application_id) AS posting_no, a.status, a.submitted_at, p.gender,
                                CASE WHEN p.birth_date IS NULL THEN NULL ELSE date_part('year', age(p.birth_date))::int END AS age,
                                e.conclusion, d.decision AS first_decision, cr.q3_grade, cr.q3_scaled, cr.interview_band, ir.tech_score, ir.provisional, h.weak_value,
                                EXISTS (SELECT 1 FROM v_exam_system_failure f WHERE f.application_id = a.application_id) AS system_failure
                         FROM applications a LEFT JOIN candidate_pii p USING (candidate_id) LEFT JOIN handoff h ON h.application_id = a.application_id
                         LEFT JOIN LATERAL (SELECT conclusion FROM screening_evaluations x WHERE x.application_id = a.application_id
                                            ORDER BY x.created_at DESC LIMIT 1) e ON true
                         LEFT JOIN v_latest_decision d ON d.application_id = a.application_id
                         LEFT JOIN coding_session cs ON cs.application_id = a.application_id LEFT JOIN coding_result cr ON cr.session_id = cs.session_id
                         LEFT JOIN interview_session s ON s.application_id = a.application_id LEFT JOIN interview_result ir ON ir.session_id = s.session_id
                         WHERE a.posting_code = %s ORDER BY a.application_id""", (posting_code,))

    @r.get("/applicants/{app_id}/resume")
    def applicant_resume(app_id: int, _: str = Depends(staff)):
        """이력서 원본(ADM-030): 인적사항(이름·성별·나이·연락처·주소)은 담당자만 본다. AI에는 가려서 보낸 글이라 이 화면과 다르다. 읽기 전용."""
        rows = P.view("""SELECT a.application_id, a.posting_code, a.status, r.headline, r.file_name, r.extracted, r.updated_at,
                                p.name, p.gender, p.birth_date, p.phone, p.email, p.address, p.github_url
                         FROM applications a LEFT JOIN resumes r ON r.application_id = a.application_id LEFT JOIN candidate_pii p ON p.candidate_id = a.candidate_id
                         WHERE a.application_id = %s""", (app_id,))
        if not rows:
            raise HTTPException(404, "지원 건이 없습니다")
        x = rows[0]
        ex = x.pop("extracted") or {}
        return {"application": {k: x[k] for k in ("application_id", "posting_code", "status", "headline", "file_name", "updated_at")},
                "pii": {k: x[k] for k in ("name", "gender", "birth_date", "phone", "email", "address", "github_url")},
                "sections": {k: ex.get(k) for k in ("educations", "awards", "careers", "certs", "trainings", "skills", "projects", "essays")},
                "warnings": ex.get("warnings") or []}

    @r.get("/coding/{app_id}")
    def coding_detail(app_id: int, _: str = Depends(staff)):
        """코딩 결과 상세(ADM-034): 요약(3번 환산·도달 등급·1·2번·기준 충족), 화상 난이도 판정, 문항별(문제·언어·제출 횟수·통과 수·그룹별·코드·코드 설명·리뷰·정답), 3번 출제 경로.
        코드 리뷰·리뷰 품질·코드 설명은 점수·등급에 반영하지 않는다. 관리자만 본다."""
        from interview_app.s1.problem_store import parse_statement
        with P.rt.connect() as c:
            cur = c.execute("""SELECT cr.q1_partial, cr.q2_partial, cr.q3_base_grade, cr.q3_grade, cr.upgrade_reason, cr.q3_partial, cr.q3_scaled, cr.interview_band, cr.band_source, cr.band_score,
                                      cr.band_items, cr.band_reason, cr.rule_band, cr.weakness_summary, cr.s1_trace, cr.fallback_flags, cr.critic_ran, cr.critic_reason, cr.no_doc_evidence,
                                      cr.related_doc_ids, cr.s1_llm_calls, cr.nli_check, g.min_q3
                               FROM coding_session cs JOIN coding_result cr ON cr.session_id = cs.session_id LEFT JOIN gate_coding_by_grade g ON g.grade = cr.q3_grade
                               WHERE cs.application_id = %s""", (app_id,))
            row = cur.fetchone()
            if row is None:
                raise HTTPException(404, "코딩 결과가 아직 없습니다")
            res = dict(zip([d.name for d in cur.description], row))
            gate = res.pop("min_q3")
            res["gate_min"], res["gate_met"] = gate, (None if gate is None or res["q3_scaled"] is None else res["q3_scaled"] >= gate)         # 추천 기준값은 DB에서 읽는다
            items = []
            for a in c.execute("""SELECT a.attempt_id, a.slot, p.problem_id, p.version, p.grade, p.type, p.origin, p.statement, p.answer_python, p.answer_java
                                  FROM coding_attempt a JOIN coding_session s USING (session_id) JOIN coding_problem p USING (problem_id, version)
                                  WHERE s.application_id = %s ORDER BY a.slot""", (app_id,)).fetchall():
                aid, slot, pid, ver, grade, typ, origin, stmt, apy, ajv = a
                subs = c.execute("""SELECT submission_id, submitted_at, language, code, note, note_suspect, case_verdicts, group_scores FROM coding_submission
                                    WHERE attempt_id=%s ORDER BY submission_id DESC""", (aid,)).fetchall()
                last = subs[0] if subs else None
                rev = c.execute("""SELECT rubric_opinions, summary, quality_eval, explain_opinion, q3_status FROM coding_review WHERE attempt_id=%s ORDER BY review_id DESC LIMIT 1""", (aid,)).fetchone()
                ps = parse_statement(stmt)
                items.append({"slot": slot, "problem_id": pid, "version": ver, "grade": grade, "type": typ, "origin": origin, "title": ps.get("title"), "statement": ps.get("statement"),
                              "parts": {"input": ps.get("입력"), "output": ps.get("출력"), "constraints": ps.get("제약"), "samples": ps.get("예시")},
                              "answer_python": apy, "answer_java": ajv, "submissions": len(subs),
                              "last": last and {"submitted_at": last[1], "language": last[2], "code": last[3], "note": last[4], "note_suspect": last[5],
                                               "pass": (last[6] or {}).get("pass"), "total": (last[6] or {}).get("total"), "verdicts": (last[6] or {}).get("verdicts"), "groups": last[7]},
                              "review": rev and {"rubric_opinions": rev[0], "summary": rev[1], "quality_eval": rev[2], "explain_opinion": rev[3], "q3_status": rev[4]}})
            meta = c.execute("""SELECT p.job_family, p.title, cs.started_at, cs.ended_at, a.status FROM applications a JOIN job_postings p USING (posting_code)
                                LEFT JOIN coding_session cs ON cs.application_id = a.application_id WHERE a.application_id = %s""", (app_id,)).fetchone()
        return {"result": res, "items": items, "meta": meta and {"job_family": meta[0], "posting_title": meta[1], "started_at": meta[2], "ended_at": meta[3], "status": meta[4]}}

    @r.get("/coding-problems")
    def coding_problems(_: str = Depends(staff)):
        """문제 은행(ADM-035): API가 만들고 자동 승인한 문제를 사후 확인한다. 읽기 전용(승인 버튼 없음). 3번 즉석 출제(ai_live)는 응시마다 새로 만들어져 코딩 결과 상세에서 본다."""
        return P.view("""SELECT p.problem_id, p.version, p.slot, p.grade, p.type, p.origin, p.status, p.approved_by, p.approved_at, p.retired_at, p.retired_by, p.retire_reason,
                                (SELECT count(*) FROM coding_wrong_code w WHERE w.problem_id = p.problem_id AND w.version = p.version) AS wrong_codes,
                                (SELECT count(*) FROM coding_attempt a WHERE a.problem_id = p.problem_id AND a.version = p.version) AS used
                         FROM coding_problem p WHERE p.origin <> 'ai_live' ORDER BY p.slot, p.problem_id, p.version""")

    @r.get("/coding-problems/{problem_id}/{version}")
    def coding_problem_detail(problem_id: str, version: int, _: str = Depends(staff)):
        from interview_app.s1.problem_store import parse_statement
        rows = P.view("""SELECT problem_id, version, slot, grade, type, mode, origin, status, statement, answer_python, answer_java, approved_by, approved_at, validated_at, time_limit_ms,
                                retired_at, retired_by, retire_reason
                         FROM coding_problem WHERE problem_id = %s AND version = %s""", (problem_id, version))
        if not rows:
            raise HTTPException(404, "문제가 없습니다")
        x = rows[0]
        ps = parse_statement(x.pop("statement"))
        wrong = P.view("SELECT wrong_id, kind, language, code FROM coding_wrong_code WHERE problem_id = %s AND version = %s ORDER BY wrong_id", (problem_id, version))
        cases = P.view("SELECT count(*) AS n, count(DISTINCT size_group) AS groups FROM coding_case WHERE problem_id = %s AND version = %s AND in_grading_set", (problem_id, version))[0]
        return {**x, "problem": ps, "wrong_codes": wrong, "grading_cases": cases}

    @r.post("/coding-problems/{problem_id}/{version}/retire")
    def coding_problem_retire(problem_id: str, version: int, b: RetireIn, who: str = Depends(staff)):
        """문제 내리기(ADM-035): 사유(필수)·담당관·시각을 남기고 retired 로. 시험에 쓰인 판본도 내리기는 된다(이미 배정된 응시에는 영향 없음). 다시 올리지 않는다(새 판본으로)."""
        if not b.reason.strip():
            raise HTTPException(400, "내리는 사유를 입력해 주세요")
        with P.rt.connect() as c:
            n = c.execute("""UPDATE coding_problem SET status='retired', retired_at=now(), retired_by=%s, retire_reason=%s
                             WHERE problem_id=%s AND version=%s AND status IN ('validated', 'approved')""", (who, b.reason.strip(), problem_id, version)).rowcount
            c.commit()
        if n != 1:
            raise HTTPException(409, "내릴 수 있는 문제(검증됨·승인됨)가 아닙니다")
        return {"retired": True}

    @r.post("/coding-problems/{problem_id}/{version}/practice")
    def coding_problem_practice(problem_id: str, version: int, b: PracticeIn, _: str = Depends(staff)):
        """관리자 미리 풀기: '관리자 미리 풀기 · 기록되지 않음'. 응시 기록·통계에 들어가지 않는다."""
        from interview_app.s1 import exam as EX
        try:
            with P.rt.connect() as c:
                return EX.practice_on_problem(c, problem_id, version, b.lang, b.code, grading=b.grading)
        except EX.ExamError as e:
            raise HTTPException(404 if e.code == "NOT_FOUND" else 400, str(e)) from None

    @r.get("/documents")
    def documents(posting_code: str, _: str = Depends(staff)):
        """1차 서류 결정 목록: AI 결론(참고)과 지금까지의 사람 결정."""
        return P.view("""SELECT a.application_id, row_number() OVER (ORDER BY a.application_id) AS posting_no, a.status, e.evaluation_id, e.conclusion, e.conclusion_reason,
                                d.decision AS latest_decision, d.decided_by, d.decided_at, e.check_in,
                                (SELECT coalesce(jsonb_agg(jsonb_build_object('requirement_id', l.requirement_id, 'kind', l.kind, 'requirement', l.requirement, 'label', l.label,
                                                                              'reason', l.reason, 'quote', l.candidate_quote) ORDER BY l.kind DESC, l.requirement_id), '[]'::jsonb)
                                   FROM screening_labels l WHERE l.evaluation_id = e.evaluation_id) AS labels
                         FROM applications a
                         LEFT JOIN LATERAL (SELECT evaluation_id, conclusion, conclusion_reason, opinion -> 'check_in_interview' AS check_in FROM screening_evaluations x
                                            WHERE x.application_id = a.application_id ORDER BY x.created_at DESC LIMIT 1) e ON true
                         LEFT JOIN v_latest_decision d ON d.application_id = a.application_id
                         WHERE a.posting_code = %s ORDER BY a.application_id""", (posting_code,))

    @r.get("/postings/{posting_code}/requirements")
    def posting_requirements(posting_code: str, _: str = Depends(staff)):
        """1차 서류 결정 화면의 '평가 기준': 이 공고에 붙은 HRQ 요건 항목(필수·우대). 읽기 전용(요건 문서는 이 화면에서 바꾸지 않는다)."""
        return P.view("""SELECT requirement_id, heading, kind FROM v_posting_requirements WHERE posting_code = %s ORDER BY kind DESC, requirement_id""", (posting_code,))

    @r.get("/coding")
    def coding_results(posting_code: str, _: str = Depends(staff)):
        """코딩 결과(관리자만): 3번 환산 점수와 도달 등급. 코드 리뷰·설명은 점수에 반영하지 않는다."""
        return P.view("""SELECT a.application_id, a.status, cs.started_at, cs.ended_at, cr.q1_partial, cr.q2_partial, cr.q3_base_grade, cr.q3_grade, cr.upgrade_reason, cr.q3_partial, cr.q3_scaled,
                                cr.interview_band, cr.fallback_flags, cr.critic_ran, cr.weakness_summary,
                                (SELECT jsonb_object_agg(t.slot::text, jsonb_build_object('pass', ls.cv->'pass', 'total', ls.cv->'total'))
                                   FROM coding_attempt t JOIN LATERAL (SELECT sb.case_verdicts AS cv FROM coding_submission sb WHERE sb.attempt_id = t.attempt_id
                                                                      ORDER BY sb.submission_id DESC LIMIT 1) ls ON true
                                  WHERE t.session_id = cs.session_id) AS passes
                         FROM applications a JOIN coding_session cs ON cs.application_id = a.application_id
                         JOIN coding_result cr ON cr.session_id = cs.session_id WHERE a.posting_code = %s ORDER BY a.application_id""", (posting_code,))

    @r.get("/ai-reviews")
    def ai_reviews(posting_code: str, _: str = Depends(staff)):
        """AI 면접 결과 목록: 화상 기술 점수(종합 점수 없음), 평가 실패 문항이 있으면 '확정 아님'(provisional). 읽기 전용."""
        rows = P.view("""SELECT a.application_id, a.status, ir.tech_score, ir.provisional, ir.provisional_reason, ir.recommendation,
                                fr.report_id, fr.report_status, fr.conclusion_display, fr.conclusion_reason, fr.tech_weaknesses,
                                EXISTS (SELECT 1 FROM v_exam_system_failure f WHERE f.application_id = a.application_id) AS system_failure,
                                EXISTS (SELECT 1 FROM v_interview_answer_review v WHERE v.application_id = a.application_id AND v.answer_source = 'text') AS text_mode,
                                EXISTS (SELECT 1 FROM v_interview_answer_review v WHERE v.application_id = a.application_id AND v.answer_edit_ratio >= %s) AS high_edit
                         FROM applications a JOIN interview_session s ON s.application_id = a.application_id
                         JOIN interview_result ir ON ir.session_id = s.session_id
                         LEFT JOIN v_final_report_display fr ON fr.application_id = a.application_id
                         WHERE a.posting_code = %s ORDER BY a.application_id""", (P.rt.settings.get("stt.edit_badge_ratio"), posting_code))   # 배지 표시만: 글로 답함(E-06)·수정률 높음(E-07). 점수·순위에 쓰지 않는다
        with P.rt.connect() as c:                                      # 글 답변이 있어도 마이크 점검 실패(E-06)로 허용된 건만 '마이크 불량'. 아니면 시험 모드에서 직접 입력·붙여 넣은 것
            for x in rows:
                x["text_mode_real"] = bool(x["text_mode"]) and text_mode_allowed(c, x["application_id"])
        return rows

    @r.get("/ai-reviews/{app_id}/turns")
    def ai_review_turns(app_id: int, _: str = Depends(staff)):
        """문항별 질문·답변(관리자만). 점수 행은 종합 보고서(/report/{app_id})의 상세에 있다."""
        with P.rt.connect() as c:
            real_text_mode = text_mode_allowed(c, app_id)               # 마이크 점검 실패로 글로 답하기가 허용된 건인지(아니면 시험 모드의 글 입력)
        rows = P.view("""SELECT t.item, t.kind, t.topic, t.band, t.depth, t.retry_of, t.retry_reason, t.supp_of, t.question, t.answer, t.answer_status,
                                sc.q AS score_q, sc.qv AS score_qv,
                                v.answer_source, v.answer_raw, v.answer_edit_ratio, v.answer_input_ms,
                                coalesce(v.answer_edit_ratio >= %s, false) AS high_edit
                         FROM interview_turn t JOIN interview_session s USING (session_id)
                         JOIN v_interview_answer_review v ON v.application_id = s.application_id AND v.item = t.item
                         LEFT JOIN LATERAL (SELECT (e->>'q')::numeric AS q, (e->>'qv')::numeric AS qv FROM interview_result ir, jsonb_array_elements(ir.score_rows) e
                                            WHERE ir.session_id = t.session_id AND (e->>'item')::int = t.item LIMIT 1) sc ON true
                         WHERE s.application_id = %s ORDER BY t.item""", (P.rt.settings.get("stt.edit_badge_ratio"), app_id))   # 인식 원본·확정 글·수정률·글 입력 시간(읽기 전용)
        for x in rows:
            x["text_mode_real"] = real_text_mode
        return rows

    @r.get("/ai-reviews/{app_id}/affect")
    def ai_review_affect(app_id: int, _: str = Depends(staff)):
        """표정 참고 수치(읽기 전용): 면접 전체 평균 지표 5개·감정별 평균·분석 상태. 점수·AI 결론·순위·judge 입력에 쓰지 않는다. 동의가 없거나 분석이 없으면 상태만 돌려준다."""
        run = P.view("""SELECT r.status, r.fail_reason, r.consent, r.face_model FROM interview_affect_run r
                        JOIN interview_session s USING (session_id) WHERE s.application_id = %s""", (app_id,))
        if not run or run[0]["status"] != "done":
            return {"status": run[0]["status"] if run else "none", "reason": run[0]["fail_reason"] if run else None, "traits": [], "emotions": []}
        traits = P.view("""SELECT v.trait, v.value FROM v_interview_affect_avg v JOIN interview_session s USING (session_id)
                           WHERE s.application_id = %s ORDER BY v.trait""", (app_id,))
        emos = P.view("""SELECT v.emotion, v.value FROM v_interview_emotion_avg v JOIN interview_session s USING (session_id)
                         WHERE s.application_id = %s ORDER BY v.value DESC""", (app_id,))
        return {"status": "done", "reason": None, "model": run[0]["face_model"], "traits": traits, "emotions": emos}

    @r.get("/ai-settings")
    def ai_settings(posting_code: str | None = None, _: str = Depends(staff)):
        """AI 화상면접 설정(읽기 전용). 값은 설정 파일에서 읽고, 첫 응시가 시작되면 잠긴다(응시 세션이 하나라도 있으면 locked)."""
        st = P.rt.settings
        locked = None
        if posting_code:
            locked = bool(P.view("""SELECT 1 FROM interview_session s JOIN applications a USING (application_id) WHERE a.posting_code = %s LIMIT 1""", (posting_code,)))
        return {"locked": locked, "max_items": st.get("interview.max_items"), "timing": st.get("interview.timing"), "branch": st.get("interview.branch"),
                "ce_relevance_min": st.get("interview.ce_relevance_min"), "followup_max_depth": st.get("interview.followup_max_depth"),
                "retry_per_topic": st.get("interview.retry_per_topic"), "question_max_chars": st.get("interview.question_max_chars"),
                "band_weight_B": st.get("interview.band_weight_B"), "depth_weight_D": st.get("interview.depth_weight_D"),
                "max_path_sum": st.get("interview.max_path_sum"), "start_band_default": st.get("interview.start_band_default"),
                "model_routing": "tier 1·2 문서가 든 질문·채점은 사내(온프레미스) 모델, tier 3은 외부 모델(화면에서 바꿀 수 없음)"}

    # ── 1차 ──
    @r.get("/postings")
    def postings(_: str = Depends(staff)):
        return P.view("""SELECT v.*, p.announce_on, p.exam_from, p.opens_at FROM v_posting_eval_status v JOIN job_postings p USING (posting_code) ORDER BY v.posting_code""")

    @r.get("/applications")
    def applications(posting_code: str, _: str = Depends(staff)):
        return P.view("""SELECT application_id, status, submitted_at FROM applications WHERE posting_code=%s ORDER BY application_id""", (posting_code,))

    @r.post("/screening/{app_id}/start")
    def screening_start(app_id: int, _: str = Depends(staff)):
        return clean(P.start_screening(app_id))

    @r.get("/screening/{app_id}")
    def screening_view(app_id: int, _: str = Depends(staff)):
        return P.view("SELECT * FROM v_screening_display WHERE application_id=%s", (app_id,))

    @r.post("/screening/{app_id}/decision")
    def screening_decision(app_id: int, d: Decision, who: str = Depends(staff)):
        if not d.reason.strip():                                       # 사유는 필수(스펙 20절 8.4). 비우면 그래프가 값을 무시해 '반영 안 됨'이 되므로 먼저 막는다
            raise HTTPException(422, "사유를 입력해 주세요 (필수)")
        out = P.decide_screening(app_id, d.decision, who, d.reason, d.evaluation_id)
        return {"outcome": out.get("hr_outcome"), "flags": out.get("flags", [])[-5:]}

    def send_invite_mail(app_id: int, who: str, base: str) -> dict:
        """응시 링크 발급(상태 invite_sent) + 안내 메일. 메일이 실패해도 발급은 되돌리지 않는다(담당관이 링크를 직접 전달할 수 있다). InviteError는 그대로 던진다."""
        token = P.send_invite(app_id, who)
        link = f"{base.rstrip('/')}/#/exam?token={token}"
        with P.rt.connect() as c:
            exp = c.execute("SELECT expires_at FROM coding_invite WHERE application_id=%s AND revoked_at IS NULL", (app_id,)).fetchone()[0]
            tries = c.execute("SELECT device_tries FROM hiring_policy WHERE id=1").fetchone()[0]
            company = P.rt.settings.get("mail.company_name")
            res = MAIL.send_logged(c, mailer(), app_id, "invite", who, lambda name: MAIL.compose_invite(company, name, link, f"{exp:%Y-%m-%d %H:%M}", tries))
        return {"token": token, "link": link, "mail": res}

    @r.post("/invite/{app_id}")
    def invite(app_id: int, request: Request, who: str = Depends(staff)):
        base = (getattr(request.app.state, "applicant_url", "") or str(request.base_url)).rstrip("/")      # 합쳐 띄운 앱(옛 /api/admin 경로)에는 주소 상태가 없다
        try:
            out = send_invite_mail(app_id, who, base)
        except InviteError as e:
            raise HTTPException(409, str(e)) from None
        return {"token": out["token"], "mail": out["mail"]}                       # 토큰은 한 번만 나간다(메일이 실패하면 담당관이 링크로 전달)

    # ── 안내 메일(불합격·보류·불참): 안내 대상 목록과 발송 ──
    @r.get("/notices/due")
    def notices_due(_: str = Depends(staff)):
        with P.rt.connect() as c:
            return BJ.notice_due(c)

    @r.post("/notices/{app_id}/send")
    def notice_send(app_id: int, who: str = Depends(staff)):
        """안내 대상(v_notice_due)에 있는 지원 건에 안내 메일을 보낸다. 실제로 발송된 경우(sent)에만 안내 기록(applicant_notice)을 쌓는다. 발신함 저장(outbox)·실패는 기록하지 않는다."""
        with P.rt.connect() as c:
            due = [d for d in BJ.notice_due(c) if d["application_id"] == app_id]
            if not due:
                raise HTTPException(409, "안내 대상이 아닙니다(이미 보냈거나 기한 밖)")
            kind, stage = due[0]["kind"], due[0]["stage"]
            retain = c.execute("SELECT retain_days FROM hiring_policy WHERE id=1").fetchone()[0]
            company = P.rt.settings.get("mail.company_name")
            res = MAIL.send_logged(c, mailer(), app_id, kind, who, lambda name: MAIL.compose_notice(kind, company, name, retain))
            if res["status"] == "sent":
                BJ.record_notice(c, app_id, kind, stage, who)
                c.commit()
        return {"kind": kind, "stage": stage, **res, "recorded": res["status"] == "sent"}

    @r.get("/names")
    def names(_: str = Depends(staff)):
        """지원 번호 → 이름(담당관 화면에서 번호와 함께 보이기 위함). 이름만 내린다(연락처·이메일 등 다른 개인정보는 없다)."""
        rows = P.view("SELECT a.application_id, p.name FROM applications a JOIN candidate_pii p USING (candidate_id)")
        return {"items": {str(x["application_id"]): x["name"] for x in rows}}

    @r.get("/mail-log")
    def mail_log(application_id: int | None = None, _: str = Depends(staff)):
        """메일 발송 시도 기록(읽기 전용): 상태·백엔드·가린 주소·오류 코드. 본문·링크·토큰은 없다."""
        return P.view("""SELECT mail_id, application_id, kind, status, backend, to_masked, error, sent_by, created_at FROM mail_log
                         WHERE (%s::bigint IS NULL OR application_id = %s) ORDER BY mail_id DESC LIMIT 200""", (application_id, application_id))

    # ── 최종 ──
    @r.post("/evaluate/{app_id}")
    def evaluate(app_id: int, _: str = Depends(staff)):
        out = P.evaluate(app_id)
        return {"report_id": out.get("report_id"), "report_status": out.get("report_status")}

    @r.post("/postings/{code}/close")
    def close_posting(code: str, b: Close, who: str = Depends(staff)):
        P.close_posting(code, who, b.reason)
        return {"closed": True}

    @r.post("/postings/{code}/rank")
    def rank(code: str, _: str = Depends(staff)):
        out = P.rank_and_open(code)
        return {"waiting": out is None or bool(out.get("ready")), "open_reports": (out or {}).get("open_reports")}

    @r.get("/postings/{code}/ranking")
    def ranking(code: str, _: str = Depends(staff)):
        return P.view("""SELECT r.*, d.conclusion_reason, d.tech_weaknesses, d.latest_decision, d.decided_by
                         FROM v_final_ranking r LEFT JOIN v_final_report_display d ON d.report_id = r.report_id
                         WHERE r.posting_code=%s ORDER BY r.rank_in_posting""", (code,))

    @r.get("/report/{app_id}")
    def report(app_id: int, _: str = Depends(staff)):
        return P.view("SELECT * FROM v_final_report_display WHERE application_id=%s", (app_id,))

    @r.post("/postings/{code}/decision")
    def final_decision(code: str, d: FinalDecision, who: str = Depends(staff)):
        if not d.reason.strip():
            raise HTTPException(422, "사유를 입력해 주세요 (필수)")
        out = P.decide_final(code, d.report_id, d.decision, who, d.reason)
        return {"outcome": out.get("hr_outcome"), "open_reports": out.get("open_reports"), "flags": out.get("flags", [])[-5:]}
    return r


def create_admin_app(rt: Runtime, *, applicant_url: str = "", pipeline: Pipeline | None = None, test_mode: bool = False) -> FastAPI:
    app = FastAPI(title="정돌 테크 채용 · 관리자", docs_url="/api/docs", openapi_url="/api/openapi.json")
    P = pipeline or Pipeline(rt)
    app.state.pipeline, app.state.rt, app.state.applicant_url = P, rt, applicant_url
    app.include_router(admin_router(P, test_mode), prefix="/api")

    @app.get("/api/config")
    def config():                                                  # 화면이 응시 링크를 만들 때 쓰는 지원자 사이트 주소(비어 있으면 같은 주소), 시험 모드면 로그인 화면에 '시험 계정 바로 로그인'
        return {"applicant_url": app.state.applicant_url, "test_mode": test_mode}

    install_common(app, site="admin", site_dir="admin")
    return app
