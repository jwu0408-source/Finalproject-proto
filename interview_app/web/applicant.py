"""지원자 사이트 (FastAPI). 공고 보기 → 접수 → 코딩 응시 → AI 화상면접. 관리자 기능은 이 앱에 없다(admin.py가 따로 가진다).

- 지원자 화면에는 점수가 나가지 않는다(문항 결과의 통과율·메시지만).
- 응시 API는 X-Invite-Token 헤더(링크 토큰)로 그 지원 건 본인인지 확인한다. 토큰은 URL에 싣지 않고 로그에 남기지 않는다.
- 시험 모드(test_mode): 코딩 모범 답안과 화상 답변 보기를 연다. 운영에서는 꺼 둔다.
- 라우터는 상대 경로로 정의한다. 이 사이트는 "/api" 아래에 붙인다.
"""
from __future__ import annotations

import asyncio
import functools
import hmac
import json
import queue
from concurrent.futures import ThreadPoolExecutor
import secrets
import threading
import time
from typing import Any

import httpx
import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from interview_app.inquiries import InquiryError, create_inquiry
from interview_app.exam_errors import REQUIRED_TRUE, consent_for_session, record_consents, record_exam_error
from interview_app.llm.providers import LLMError
from interview_app.pipeline import Pipeline
from interview_app.redis_store import DraftStore, TimerStore
from interview_app.runtime import Runtime
from interview_app.s0 import pdf_extract
from interview_app.s0.invite import InviteError, hash_token
from interview_app.s1 import exam as exam_mod
from interview_app.s1.exam import ExamError
from interview_app.device_check import DeviceError, record_check, text_mode_allowed
from interview_app import affect as AFF
from interview_app.affect_agent import run_affect_agent
from interview_app.rtc import RtcHub
from interview_app.s0 import resume_form as RF
from interview_app.stt import DraftSigner, SttError, edit_ratio
from interview_app.web import accounts as AC
from interview_app.web import google_auth as G
from interview_app.web.common import clean, install_common


class OpenExam(BaseModel):
    token: str


class DraftIn(BaseModel):                     # 작성 중인 코드 초안(제출 전 임시 보관)
    code: str = ""
    lang: str = ""
    note: str = ""


class Submit(BaseModel):
    slot: int
    lang: str
    code: str
    note: str = ""


class TtsIn(BaseModel):
    text: str


class Answer(BaseModel):
    text: str
    kind: str = "answer"
    input_ms: int | None = None                  # 글로 답하기: 첫 입력~제출 시간(ms, 화면이 잰 값. 담당관 참고용)


class RunSamples(BaseModel):
    slot: int
    lang: str
    code: str


class ConfirmIn(BaseModel):
    token: str                                   # 음성 인식 직후 서버가 준 확인 토큰(원본·문항·시각 서명)
    text: str                                    # 지원자가 확인·수정한 글


class FormApplyIn(BaseModel):
    posting_code: str
    form: dict
    consent_overseas: bool = True


class FormEditIn(BaseModel):
    form: dict
    consent_overseas: bool = True


class RtcOfferIn(BaseModel):
    sdp: str
    type: str


class DeviceCheckIn(BaseModel):
    camera: bool
    mic: bool
    identity: bool | None = None                 # 본인 확인(아직 구현 전이라 없으면 통과로 본다)


class SignupIn(BaseModel):
    email: str
    password: str
    name: str
    phone: str
    agree: bool = False                      # 이용약관·개인정보 처리 동의(필수). 계정 단위 동의 기록 칸은 아직 없어 저장하지 않고 가입 조건으로만 확인한다


class LoginIn(BaseModel):
    email: str
    password: str


class ProfileIn(BaseModel):
    name: str
    phone: str


class PasswordIn(BaseModel):
    old: str
    new: str


class ConsentsIn(BaseModel):
    audio: bool
    ai_eval: bool
    overseas: bool
    privacy: bool = True
    face_match: bool = False
    affect: bool = False


class InquiryIn(BaseModel):
    kind: str
    body: str


class AccountInquiryIn(InquiryIn):
    application_id: int


class StartIn(BaseModel):
    consent_api: bool = True                 # 국외(외부 API) 전송 동의 — 장치 점검·동의 화면의 필수 동의


POSTING_PHASE_SQL = """
    WITH rq AS (                                  -- 공고마다 필수·우대 요건의 제목(채용 홈 공고 카드용). 평가 판정·점수·근거는 들어 있지 않다
        SELECT posting_code,
               array_agg(trim(replace(heading, requirement_id, '')) ORDER BY requirement_id) FILTER (WHERE kind = 'required')  AS req_titles,
               array_agg(trim(replace(heading, requirement_id, '')) ORDER BY requirement_id) FILTER (WHERE kind = 'preferred') AS pref_titles
        FROM v_posting_requirements GROUP BY posting_code)
    SELECT p.posting_code, p.title, p.job_family, f.name AS job_family_name, p.career_level AS level, p.opens_at, p.apply_until, p.close_at,
           p.headcount, p.announce_on, p.exam_from, rq.req_titles, rq.pref_titles,
           CASE WHEN p.status <> 'open' OR posting_closed(p.posting_code) THEN 'past'
                WHEN p.opens_at IS NOT NULL AND p.opens_at > CURRENT_DATE THEN 'upcoming'
                WHEN p.apply_until IS NOT NULL AND p.apply_until <= now() THEN 'screening'
                ELSE 'open' END AS phase
    FROM job_postings p JOIN job_families f ON f.code = p.job_family LEFT JOIN rq ON rq.posting_code = p.posting_code
    WHERE p.status IN ('open', 'closed')"""


def clean_sample_answer(raw: str) -> str | None:
    """시험용 예시 답변 응답에서 답변 글만 꺼낸다. 온프레미스 호출은 JSON 출력을 강제하므로 {"answer": ...} 같은 껍데기를 벗기고,
    시스템 문구를 되풀이한 응답({"role": ...}·'helpful assistant')이나 비어 있는 응답은 버린다(None)."""
    s = (raw or "").strip()
    if not s:
        return None
    try:
        v = json.loads(s)
    except ValueError:
        v = None
    if v is None:
        text = s
    elif isinstance(v, str):
        text = v
    elif isinstance(v, dict):
        if "role" in v:
            return None
        text = next((v[k] for k in ("answer", "content", "text", "response", "답변") if isinstance(v.get(k), str)), None)
    else:
        return None
    text = (text or "").strip()
    if not text or text.startswith(("{", "[")) or "helpful assistant" in text.lower():
        return None
    return text


class SampleReq(BaseModel):                  # 모듈 수준이어야 FastAPI가 본문 모델로 읽는다(타입 힌트가 문자열이라 함수 안 클래스는 못 찾는다)
    question: str
    situation: str = ""
    item: int | None = None                  # 지금 문항 번호(그 문항의 보안 등급으로 어느 모델에 보낼지 정한다)


def answer_tier(min_tier) -> int:
    """모범 답안을 쓸 때 라우터에 알려 줄 보안 등급. 모르면 1(가장 엄격 = 온프레미스만). tier 1·2는 그대로, 그 밖(0·3)은 공개(3)로 본다(S2 LabRouter와 같은 규칙)."""
    return min_tier if min_tier in (1, 2) else (3 if min_tier is not None else 1)


def applicant_router(rt: Runtime, P: Pipeline, test_mode: bool = False) -> APIRouter:
    run_gate = threading.BoundedSemaphore(rt.settings.get("exam.run_max_concurrent"))                  # 예제 실행 동시 수 상한
    hub = RtcHub(rt.settings)                                                                          # WebRTC 수신(음성·영상 트랙). 서버 한 프로세스 안에서만 산다
    affect_pool = ThreadPoolExecutor(max_workers=1)                                                    # 표정 분석은 한 번에 하나(CPU)
    affect_results: dict[int, dict[int, dict]] = {}                                                    # 지원 건 → 문항 → {frames, found, mean}(숫자뿐, 프레임은 분석 뒤 버린다)
    affect_jobs: dict[int, list] = {}
    stash: dict[int, object] = {}                                                                      # 음성 확인 단계 동안 들고 있는 답변 구간(프레임)

    def affect_consent(app_id: int) -> bool:
        """표정 참고 수치: 설정이 켜져 있고 지원자가 동의했을 때만 영상을 받고 분석한다."""
        if not rt.settings.get("affect.enabled"):
            return False
        with rt.connect() as c:
            row = c.execute("SELECT agreed FROM applicant_consents WHERE application_id=%s AND kind='affect'", (app_id,)).fetchone()
        return bool(row and row[0])

    def emotion_model():
        if rt.emotion is None:
            rt.emotion = AFF.EmotionModel(rt.settings)
        return rt.emotion

    def latest_item(app_id: int) -> int | None:
        with rt.connect() as c:
            return c.execute("SELECT max(t.item) FROM interview_turn t JOIN interview_session s USING (session_id) WHERE s.application_id=%s", (app_id,)).fetchone()[0]

    def finalize_affect(app_id: int) -> None:
        """면접이 끝난 뒤(끝 일괄): 분석이 끝나기를 잠시 기다렸다가 run 행과 문항별 값을 저장한다. 실패해도 면접 결과에 영향이 없다."""
        try:
            for f in affect_jobs.pop(app_id, []):
                f.result(timeout=rt.settings.get("affect.finalize_wait_s"))
            with rt.connect() as c:
                AFF.seed_pad(c, rt.settings)
                AFF.finalize(c, rt.settings, app_id, affect_results.pop(app_id, {}), model_name=rt.settings.get("affect.model"))
            if rt.affect_agent_llm is not None:                                                        # affect_agent: 수치를 설명하는 글(온프레미스). 실패하면 수치만 남는다
                run_affect_agent(rt.connect, rt.settings, app_id, rt.affect_agent_llm)
        except Exception:                                                                              # noqa: BLE001
            pass

    def run_answer(app_id: int, fn) -> dict:
        """답변을 S2에 넘기고(fn = P.answer 호출), 이 답변 구간의 영상 프레임을 그 문항 번호에 붙여 분석한다. 마지막 문항이면 끝 일괄(finalize_affect)을 시작한다."""
        seg = stash.pop(app_id, None) or hub.take_segment(app_id)
        out = clean(fn())
        tts_prefetch(out.get("question"))
        item = latest_item(app_id)
        if seg is not None and getattr(seg, "frames", None) and item is not None:
            frames = list(seg.frames)
            seg.frames.clear()

            def job(frames=frames, item=item):
                affect_results.setdefault(app_id, {})[item] = AFF.analyze_frames(emotion_model(), frames)
            affect_jobs.setdefault(app_id, []).append(affect_pool.submit(job))
        if out.get("question") is None:
            threading.Thread(target=finalize_affect, args=(app_id,), daemon=True).start()
        return out

    r = APIRouter()

    def invitee_any(app_id: int, x_invite_token: str = Header(default="")) -> tuple[int, str]:
        """응시 링크 토큰이 이 지원 건의 것인지 본다(해시 비교). 상태는 보지 않는다(응시를 마친 뒤 문의 등). (app_id, 상태)를 돌려준다."""
        if not x_invite_token:
            raise HTTPException(401, "X-Invite-Token 헤더가 필요합니다")
        with rt.connect() as c:
            row = c.execute("""SELECT i.token_hash, a.status FROM coding_invite i JOIN applications a USING (application_id)
                               WHERE i.application_id=%s AND i.revoked_at IS NULL""", (app_id,)).fetchone()
        if row is None or not hmac.compare_digest(row[0], hash_token(x_invite_token)):
            raise HTTPException(403, "응시 링크가 맞지 않습니다")
        return app_id, row[1]

    def invitee(got: tuple[int, str] = Depends(invitee_any)) -> int:
        """위에 더해 코딩·화상 중인 건만."""
        if got[1] not in ("coding", "interview"):
            raise HTTPException(409, f"지금은 응시할 수 없는 상태입니다({got[1]})")
        return got[0]

    def guarded(route: str):
        """응시 중 처리되지 않은 서버 오류를 기록한다(record_exam_error: 담당관 화면 '시스템 장애로 중단' 표시용). 응답에는 오류 본문을 싣지 않는다."""
        def deco(fn):
            @functools.wraps(fn)
            def inner(*a, **kw):
                try:
                    return fn(*a, **kw)
                except HTTPException:
                    raise
                except Exception as e:                                                         # noqa: BLE001
                    app_id = kw.get("app_id")
                    if app_id is not None:
                        try:
                            with rt.connect() as c:
                                record_exam_error(c, app_id, f"{type(e).__name__} · {route}")
                        except Exception:                                                      # noqa: BLE001  기록이 실패해도 원래 오류 응답을 막지 않는다
                            pass
                    raise HTTPException(500, "서버 오류로 처리하지 못했습니다. 잠시 뒤 다시 시도하거나 문의해 주세요") from None
            return inner
        return deco

    def safe_bg(route: str, fn):
        def run(app_id: int):
            try:
                fn(app_id)
            except Exception as e:                                                             # noqa: BLE001
                with rt.connect() as c:
                    record_exam_error(c, app_id, f"{type(e).__name__} · {route}")
        return run


    @r.post("/interview/{app_id}/rtc/offer")
    async def rtc_offer(app_id: int, b: RtcOfferIn, _: int = Depends(invitee)):
        """WebRTC 연결(필수요청사항): 브라우저의 음성(항상)·영상(감정 분석 동의가 있을 때만) 트랙을 서버가 받는다. 연결이 안 되면 화면은 기존 업로드 방식으로 대신한다.
        (aiortc 연결은 서버의 이벤트 루프 위에서 살아야 해서 async로 둔다. guarded는 동기 함수용이라 오류 처리는 여기서 직접 한다.)"""
        try:
            video = await asyncio.to_thread(affect_consent, app_id)
            ans = await hub.offer(app_id, b.sdp, b.type, allow_video=video)
            return {**ans, "video": video}
        except Exception as e:                                                                         # noqa: BLE001
            try:
                def rec():
                    with rt.connect() as c:
                        record_exam_error(c, app_id, f"{type(e).__name__} · interview/rtc-offer")
                await asyncio.to_thread(rec)
            except Exception:                                                                          # noqa: BLE001
                pass
            raise HTTPException(500, "WebRTC 연결을 만들지 못했습니다") from None

    @r.post("/interview/{app_id}/rtc/segment/start")
    @guarded("interview/rtc-segment")
    def rtc_segment_start(app_id: int, _: int = Depends(invitee)):
        """답변 시작: 이 시각부터 답변 끝까지의 음성·영상만 모은다(생각 시간은 모으지 않음)."""
        return {"ok": hub.start_segment(app_id)}
    signer = DraftSigner()                                                       # 인식 원본 확인 토큰 서명(저장 없음)

    # ── 지원자 계정 (E-01) ──
    def current_account(request: Request) -> dict | None:
        with rt.connect() as c:
            return AC.account_for(c, request.cookies.get(AC.COOKIE))

    def acct_error(e: AC.AccountError, status: int = 400) -> JSONResponse:
        return JSONResponse({"error": e.code, "detail": e.message}, status_code=status)

    def need_login() -> JSONResponse:
        return JSONResponse({"error": "LOGIN_REQUIRED", "detail": "로그인이 필요합니다"}, status_code=401)

    @r.post("/account/signup")
    def signup(b: SignupIn):
        if not b.agree:
            return JSONResponse({"error": "AGREE_REQUIRED", "detail": "이용약관과 개인정보 처리에 동의해야 가입할 수 있습니다"}, status_code=400)
        try:
            with rt.connect() as c:
                AC.signup(c, rt.settings, email=b.email, password=b.password, name=b.name, phone=b.phone)
        except AC.AccountError as e:
            return acct_error(e, 409 if e.code == "EMAIL_TAKEN" else 400)
        return {"ok": True}

    @r.post("/account/login")
    def login(b: LoginIn, response: Response):
        try:
            with rt.connect() as c:
                token, expires = AC.login(c, rt.settings, email=b.email, password=b.password)
        except AC.AccountError as e:
            return acct_error(e, 429 if e.code == "LOGIN_LOCKED" else 401)
        response.set_cookie(AC.COOKIE, token, httponly=True, samesite="lax", max_age=int(rt.settings.get("accounts.session_hours") * 3600))
        return {"ok": True}

    @r.post("/account/logout")
    def logout(request: Request, response: Response):
        with rt.connect() as c:
            AC.logout(c, request.cookies.get(AC.COOKIE))
        response.delete_cookie(AC.COOKIE)
        return {"ok": True}

    @r.get("/account/me")
    def me(request: Request):
        acc = current_account(request)
        base = {"apply_requires_login": bool(rt.settings.get("accounts.apply_requires_login")), "google_enabled": G.enabled(rt.settings)}
        if acc is None:
            return {"logged_in": False, **base}
        with rt.connect() as c:
            busy = AC.in_progress_count(c, acc["candidate_id"])
            has_pw = c.execute("SELECT password_hash IS NOT NULL FROM applicant_accounts WHERE account_id=%s", (acc["account_id"],)).fetchone()[0]
            google = G.linked(c, acc["account_id"])
        return {"logged_in": True, "email": acc["email"], "name": acc["name"], "phone": acc["phone"], "in_progress": busy,
                "needs_phone": not acc["phone"], "has_password": has_pw, "google_linked": google, **base}

    # ── 구글 가입·로그인 (DB 0040) ──
    def to_site(path: str) -> RedirectResponse:
        return RedirectResponse("/" + path, status_code=303)

    @r.get("/auth/google/start")
    def google_start(request: Request, mode: str = "login", next: str = "#/"):
        """구글 인증 화면으로 보낸다. mode=link 는 로그인한 사람이 내 계정에 구글을 연결할 때."""
        if not G.enabled(rt.settings):
            return to_site("#/login?err=GOOGLE_DISABLED")
        if mode == "link" and current_account(request) is None:
            return to_site("#/login?err=LOGIN_REQUIRED")
        try:
            url, cookie = G.start(rt.settings, mode=mode, nxt=next)
        except AC.AccountError:
            return to_site("#/login?err=BAD_MODE")
        resp = RedirectResponse(url, status_code=303)
        resp.set_cookie(G.STATE_COOKIE, cookie, httponly=True, samesite="lax", max_age=int(rt.settings.get("google_auth.state_ttl_s")))
        return resp

    @r.get("/auth/google/callback")
    def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
        ck = G.read_cookie(request.cookies.get(G.STATE_COOKIE), rt.settings)
        def back(path: str) -> RedirectResponse:
            resp = to_site(path)
            resp.delete_cookie(G.STATE_COOKIE)
            return resp
        if ck is None or not state or not hmac.compare_digest(state, ck["s"]):                           # 이 브라우저가 시작한 인증이 아니면 버린다(state 불일치·만료)
            return back("#/login?err=GOOGLE_STATE")
        where = "#/me" if ck["m"] == "link" else "#/login"
        if error or not code:
            return back(f"{where}?err=GOOGLE_DENIED")
        try:
            claims = (rt.google or G.exchange)(code, ck["v"], rt.settings)
            who = G.check_claims(claims, ck["n"])
            with rt.connect() as c:
                if ck["m"] == "link":
                    acc = current_account(request)
                    if acc is None:
                        return back("#/login?err=LOGIN_REQUIRED")
                    G.link(c, acc["account_id"], who)
                    return back("#/me?ok=GOOGLE_LINKED")
                token, expires, created = G.login_or_signup(c, rt.settings, who)
                needs_phone = created or not (current_account_by_token(c, token) or {}).get("phone")
        except AC.AccountError as e:
            return back(f"{where}?err={e.code}")
        except Exception:                                                                                # noqa: BLE001  구글 서버 장애 등
            return back(f"{where}?err=GOOGLE_EXCHANGE_FAILED")
        resp = to_site(("#/phone?next=" + ck["x"].replace("#", "%23")) if needs_phone else ck["x"])
        resp.delete_cookie(G.STATE_COOKIE)
        resp.set_cookie(AC.COOKIE, token, httponly=True, samesite="lax", max_age=int(rt.settings.get("accounts.session_hours") * 3600))
        return resp

    def current_account_by_token(conn, token: str) -> dict | None:
        return AC.account_for(conn, token)

    @r.patch("/account/me")
    def update_me(b: ProfileIn, request: Request):
        acc = current_account(request)
        if acc is None:
            return need_login()
        try:
            with rt.connect() as c:
                AC.update_profile(c, acc["account_id"], name=b.name, phone=b.phone)
        except AC.AccountError as e:
            return acct_error(e)
        return {"ok": True}

    @r.post("/account/password")
    def change_pw(b: PasswordIn, request: Request):
        acc = current_account(request)
        if acc is None:
            return need_login()
        try:
            with rt.connect() as c:
                AC.change_password(c, rt.settings, acc["account_id"], old=b.old, new=b.new, keep_token=request.cookies.get(AC.COOKIE))
        except AC.AccountError as e:
            return acct_error(e, 401 if e.code == "LOGIN_FAILED" else 400)
        return {"ok": True}

    @r.delete("/account/me")
    def delete_me(request: Request, response: Response):
        acc = current_account(request)
        if acc is None:
            return need_login()
        try:
            with rt.connect() as c:
                AC.withdraw(c, acc["account_id"])
        except AC.AccountError as e:
            return acct_error(e, 409 if e.code == "ACTIVE_APPLICATIONS" else 400)
        response.delete_cookie(AC.COOKIE)
        return {"ok": True}

    @r.get("/account/applications")
    def my_apps(request: Request):
        """내 지원 현황: 공고·상태·접수일만. 점수·판정·AI 근거는 없다. 응시 링크는 담당관이 발송한 안내로만 받는다."""
        acc = current_account(request)
        if acc is None:
            return need_login()
        with rt.connect() as c:
            return {"items": AC.my_applications(c, acc["account_id"])}

    @r.get("/account/notices")
    def my_notices(request: Request):
        """알림 버튼: 담당관이 보낸 안내(합격·불합격·보류·미응시) 목록. 읽음 표시는 브라우저가 기억한다(DB 변경 없음)."""
        acc = current_account(request)
        if acc is None:
            return need_login()
        with rt.connect() as c:
            return {"items": AC.my_notices(c, acc["account_id"])}

    # ── 공개: 접수 중인 공고 ──
    @r.get("/postings")
    def open_postings(all: bool = False):
        """공고 목록. 기본은 접수 중인 것만(옛 동작), all=1이면 4상태(open 접수 중 · upcoming 접수 예정 · screening 서류 심사 중 · past 지난 공고)를 모두 준다."""
        rows = P.view(POSTING_PHASE_SQL + " ORDER BY p.posting_code")
        return {"items": rows if all else [x for x in rows if x["phase"] == "open"]}

    # ── 접수 ──
    def extract_raw(data: bytes, candidate_code: str, posting_code: str, file_name: str | None) -> dict:
        prov = rt.router.onprem                                      # 가리기 전 개인정보가 든 글은 온프레미스로만
        return pdf_extract.to_raw(data, lambda p: prov.chat(p, max_tokens=rt.settings.get("screening.pdf_extract_max_tokens")),
                                  candidate_code=candidate_code, posting_code=posting_code, file_name=file_name or "resume.pdf")

    @r.post("/account/applications/{application_id}/resume")
    async def edit_resume(application_id: int, request: Request, file: UploadFile = File(...), consent_overseas: bool = Form(True)):
        """지원서 수정(CAN-005): 접수 마감 전·1차 평가 시작 전·접수(submitted) 상태일 때만. 내 지원 건만. 새 PDF가 검증을 통과하면 같은 공고의 기존 접수본을 바꿔 적재한다
        (load_one replace — 접수번호가 새로 매겨진다). 수정 가능 여부는 DB 함수 resume_editable() 이 판정한다."""
        acc = current_account(request)
        if acc is None:
            return need_login()
        with rt.connect() as c:
            row = c.execute("""SELECT a.posting_code, k.candidate_code, resume_editable(a.application_id)
                               FROM applications a JOIN candidates k USING (candidate_id) JOIN applicant_accounts ac ON ac.candidate_id = a.candidate_id
                               WHERE a.application_id=%s AND ac.account_id=%s""", (application_id, acc["account_id"])).fetchone()
        if row is None:
            return JSONResponse({"error": "NOT_FOUND", "detail": "내 지원 건이 아닙니다"}, status_code=404)
        if not row[2]:
            return JSONResponse({"error": "RESUME_EDIT_CLOSED", "detail": "접수가 마감되었거나 1차 심사가 시작되어 지원서를 고칠 수 없습니다"}, status_code=409)
        data = await file.read()
        try:
            raw = extract_raw(data, row[1], row[0], file.filename)
        except pdf_extract.ExtractError as e:
            return JSONResponse({"application_id": None, "error": e.code, "issues": []}, status_code=422)
        try:
            out = P.apply(raw, consent_overseas=consent_overseas, replace=True)
        except psycopg.errors.ForeignKeyViolation:
            return JSONResponse({"error": "RESUME_REPLACE_BLOCKED", "detail": "이 지원 건에 연결된 기록(문의 등)이 있어 바꿔 올릴 수 없습니다. 문의하기로 알려 주세요"}, status_code=409)
        return JSONResponse({"application_id": out["application_id"], "blocked": out["blocked"], "issues": out["issues"]}, status_code=422 if out["blocked"] else 200)

    def form_error(e: RF.FormError) -> JSONResponse:
        return JSONResponse({"application_id": None, "error": e.code, "detail": e.detail or "입력값을 확인해 주세요", "issues": []}, status_code=422)

    @r.post("/resume/extract")
    async def resume_extract(request: Request, file: UploadFile = File(...)):
        """PDF를 올리면 내용을 읽어 **입력 양식을 채워 돌려준다**(저장하지 않는다). 지원자가 고친 뒤 양식으로 제출한다. 읽기는 온프레미스에서만 한다."""
        if current_account(request) is None and rt.settings.get("accounts.apply_requires_login"):
            return JSONResponse({"error": "LOGIN_REQUIRED", "detail": "로그인이 필요합니다"}, status_code=401)
        data = await file.read()
        try:
            raw = await asyncio.to_thread(extract_raw, data, "PREFILL", "PREFILL", file.filename)
        except pdf_extract.ExtractError as e:
            return JSONResponse({"error": e.code, "detail": "이력서를 읽지 못했습니다. 직접 입력해 주세요"}, status_code=422)
        form = RF.form_from_raw(raw, raw.get("pii"))
        hl = pdf_extract.header_lines(data)                          # 머리말 3줄(지원 직무·소개 첫 줄·둘째 줄)은 PDF 글에서 직접 읽는다(모델은 한 줄로 합치는 일이 있다)
        if hl:
            form["headline_lines"], form["headline"] = hl, " ".join(hl)
        return {"form": form}

    @r.post("/apply/form")
    def apply_form(b: FormApplyIn, request: Request):
        """지원서를 양식으로 입력·수정해 접수(CAN-005). PDF 경로와 같은 검증·적재를 쓴다."""
        ph = [x for x in P.view(POSTING_PHASE_SQL + " AND p.posting_code=%s", (b.posting_code,))]
        if not ph or ph[0]["phase"] != "open":
            return JSONResponse({"application_id": None, "error": "POSTING_NOT_OPEN", "issues": []}, status_code=409)
        acc = current_account(request)
        if acc is None and rt.settings.get("accounts.apply_requires_login"):
            return JSONResponse({"application_id": None, "error": "LOGIN_REQUIRED", "issues": []}, status_code=401)
        if acc is not None and not acc["phone"]:                                                         # 구글로 가입하고 휴대폰을 아직 입력하지 않았다
            return JSONResponse({"application_id": None, "error": "PHONE_REQUIRED", "detail": "휴대폰 번호를 먼저 입력해 주세요", "issues": []}, status_code=403)
        with rt.connect() as c:
            code = AC.candidate_code_for(c, acc) if acc else None
            if code and c.execute("""SELECT 1 FROM applications a JOIN candidates k USING (candidate_id) WHERE k.candidate_code=%s AND a.posting_code=%s""",
                                  (code, b.posting_code)).fetchone():
                return JSONResponse({"application_id": None, "error": "DUPLICATE_APPLICATION", "issues": []}, status_code=409)
        code = code or ("C" + secrets.token_hex(5))
        try:
            raw = RF.raw_from_form(b.form, rt.settings, candidate_code=code, posting_code=b.posting_code)
        except RF.FormError as e:
            return form_error(e)
        out = P.apply(raw, consent_overseas=b.consent_overseas)
        if acc and out.get("application_id") and not out["blocked"]:
            with rt.connect() as c:
                AC.link_candidate(c, acc["account_id"], code)
        return JSONResponse({"application_id": out["application_id"], "blocked": out["blocked"], "issues": out["issues"]}, status_code=422 if out["blocked"] else 200)

    @r.get("/account/applications/{application_id}/resume/form")
    def resume_form_get(application_id: int, request: Request):
        """내 지원서를 입력 양식 모양으로 돌려준다(수정 화면용). 내 지원 건만."""
        acc = current_account(request)
        if acc is None:
            return need_login()
        with rt.connect() as c:
            row = c.execute("""SELECT r.extracted, resume_editable(a.application_id), a.candidate_id FROM applications a JOIN resumes r ON r.application_id = a.application_id
                               JOIN applicant_accounts ac ON ac.candidate_id = a.candidate_id WHERE a.application_id=%s AND ac.account_id=%s""",
                            (application_id, acc["account_id"])).fetchone()
            if row is None:
                return JSONResponse({"error": "NOT_FOUND", "detail": "내 지원 건이 아닙니다"}, status_code=404)
            pii = c.execute("SELECT name, gender, birth_date, phone, email, address, github_url FROM candidate_pii WHERE candidate_id=%s", (row[2],)).fetchone()
        pii_d = dict(zip(RF.PII_KEYS, pii)) if pii else {}
        if pii_d.get("birth_date") is not None:
            pii_d["birth_date"] = str(pii_d["birth_date"])
        return {"form": RF.form_from_raw(row[0], pii_d), "editable": bool(row[1])}

    @r.put("/account/applications/{application_id}/resume/form")
    def resume_form_put(application_id: int, b: FormEditIn, request: Request):
        """지원서 수정(CAN-005): 양식 값으로 기존 접수본을 바꿔 적재한다. 가능한 때는 PDF 수정과 같다(접수 상태·마감 전·1차 평가 시작 전, DB 함수 resume_editable)."""
        acc = current_account(request)
        if acc is None:
            return need_login()
        with rt.connect() as c:
            row = c.execute("""SELECT a.posting_code, k.candidate_code, resume_editable(a.application_id)
                               FROM applications a JOIN candidates k USING (candidate_id) JOIN applicant_accounts ac ON ac.candidate_id = a.candidate_id
                               WHERE a.application_id=%s AND ac.account_id=%s""", (application_id, acc["account_id"])).fetchone()
        if row is None:
            return JSONResponse({"error": "NOT_FOUND", "detail": "내 지원 건이 아닙니다"}, status_code=404)
        if not row[2]:
            return JSONResponse({"error": "RESUME_EDIT_CLOSED", "detail": "접수가 마감되었거나 1차 심사가 시작되어 지원서를 고칠 수 없습니다"}, status_code=409)
        try:
            raw = RF.raw_from_form(b.form, rt.settings, candidate_code=row[1], posting_code=row[0])
        except RF.FormError as e:
            return form_error(e)
        try:
            out = P.apply(raw, consent_overseas=b.consent_overseas, replace=True)
        except psycopg.errors.ForeignKeyViolation:
            return JSONResponse({"error": "RESUME_REPLACE_BLOCKED", "detail": "이 지원 건에 연결된 기록(문의 등)이 있어 바꿔 올릴 수 없습니다. 문의하기로 알려 주세요"}, status_code=409)
        return JSONResponse({"application_id": out["application_id"], "blocked": out["blocked"], "issues": out["issues"]}, status_code=422 if out["blocked"] else 200)

    @r.post("/apply")
    async def apply(request: Request, posting_code: str = Form(...), file: UploadFile = File(...), consent_overseas: bool = Form(True)):
        ph = [x for x in P.view(POSTING_PHASE_SQL + " AND p.posting_code=%s", (posting_code,))]
        if not ph or ph[0]["phase"] != "open":                     # 접수 중인 공고에만 지원할 수 있다(예정·심사 중·지난 공고는 거절)
            return JSONResponse({"application_id": None, "error": "POSTING_NOT_OPEN", "issues": []}, status_code=409)
        acc = current_account(request)
        if acc is None and rt.settings.get("accounts.apply_requires_login"):
            return JSONResponse({"application_id": None, "error": "LOGIN_REQUIRED", "issues": []}, status_code=401)
        if acc is not None and not acc["phone"]:                                                         # 구글로 가입하고 휴대폰을 아직 입력하지 않았다
            return JSONResponse({"application_id": None, "error": "PHONE_REQUIRED", "detail": "휴대폰 번호를 먼저 입력해 주세요", "issues": []}, status_code=403)
        with rt.connect() as c:
            code = AC.candidate_code_for(c, acc) if acc else None
            if code and c.execute("""SELECT 1 FROM applications a JOIN candidates k USING (candidate_id) WHERE k.candidate_code=%s AND a.posting_code=%s""",
                                  (code, posting_code)).fetchone():
                return JSONResponse({"application_id": None, "error": "DUPLICATE_APPLICATION", "issues": []}, status_code=409)    # 같은 공고 중복만 막는다(D1-A)
        data = await file.read()
        code = code or ("C" + secrets.token_hex(5))
        try:
            raw = extract_raw(data, code, posting_code, file.filename)
        except pdf_extract.ExtractError as e:
            return JSONResponse({"application_id": None, "error": e.code, "issues": []}, status_code=422)
        out = P.apply(raw, consent_overseas=consent_overseas)
        if acc and out.get("application_id") and not out["blocked"]:
            with rt.connect() as c:
                AC.link_candidate(c, acc["account_id"], code)                                # 첫 지원이면 계정에 후보를 묶는다
        return JSONResponse({"application_id": out["application_id"], "blocked": out["blocked"], "issues": out["issues"]},
                            status_code=422 if out["blocked"] else 200)

    # ── 코딩 ──
    @r.post("/exam/open")
    def exam_open(b: OpenExam):
        try:
            return P.open_exam(b.token)
        except InviteError as e:
            if e.code in ("EXAM_NOT_YET", "EXAM_TOO_LATE"):          # 응시 기간 아님 / 마지막 시작 시각 뒤: 링크는 사용 처리되지 않았다
                at = e.info.get("start_at") or e.info.get("last_start_at")
                return JSONResponse({"error": e.code, "start_at": e.info["start_at"].isoformat() if e.info.get("start_at") else None,
                                     "last_start_at": e.info["last_start_at"].isoformat() if e.info.get("last_start_at") else None,
                                     "detail": "응시 기간이 아닙니다" if e.code == "EXAM_NOT_YET" else "마지막 시작 시각이 지났습니다", "at": at.isoformat() if at else None}, status_code=409)
            raise HTTPException(403, str(e)) from None
        except ExamError as e:
            raise HTTPException(503, str(e)) from None

    @r.post("/exam/{app_id}/consents")
    def exam_consents(app_id: int, b: ConsentsIn, _: int = Depends(invitee)):
        """장치 점검·동의 화면의 동의 기록(같은 키 덮어쓰기). 음성 녹음·AI 평가 활용은 동의해야 응시를 이어갈 수 있다. 국외 전송을 거절하면 전부 온프레미스로 진행한다."""
        vals = b.model_dump()
        if not all(vals[k] for k in REQUIRED_TRUE):
            return JSONResponse({"error": "CONSENT_REQUIRED", "detail": "음성 녹음과 AI 평가 활용에 동의해야 응시를 이어갈 수 있습니다"}, status_code=400)
        with rt.connect() as c:
            record_consents(c, app_id, vals)
        return {"ok": True}

    @r.post("/exam/{app_id}/heartbeat")
    def exam_heartbeat(app_id: int, _: int = Depends(invitee)):
        """응시 접속 신호(0036). 응시 링크 토큰이 이 지원 건의 것이고 응시 중(coding·interview)일 때만 기록한다(invitee). phase는 서버가 상태로 정한다.
        끊김(exam.inactive_minutes)·기간 끝 뒤 추가 시간 판정에만 쓰이며 점수·상태와 무관하다."""
        with rt.connect() as c:
            c.execute("""INSERT INTO exam_heartbeat (application_id, phase, last_seen_at)
                         SELECT application_id, CASE status WHEN 'interview' THEN 'interview' ELSE 'coding' END, now() FROM applications WHERE application_id=%s
                         ON CONFLICT (application_id) DO UPDATE SET phase = EXCLUDED.phase, last_seen_at = EXCLUDED.last_seen_at""", (app_id,))
            c.commit()
        return {"ok": True}

    @r.post("/exam/{app_id}/inquiries")
    def exam_inquiry(app_id: int, b: InquiryIn, got: tuple[int, str] = Depends(invitee_any)):
        """응시 중·응시 뒤 문의(장치 점검 실패·시스템 오류·기타). 응시 링크 토큰이 이 건의 것이면 상태와 상관없이 받는다. 상태·점수에는 영향이 없다."""
        try:
            with rt.connect() as c:
                return {"inquiry_id": create_inquiry(c, rt.settings, app_id, b.kind, b.body)}
        except InquiryError as e:
            return JSONResponse({"error": e.code, "detail": e.message}, status_code=429 if e.code == "INQUIRY_LIMIT" else 400)

    @r.post("/account/inquiries")
    def account_inquiry(b: AccountInquiryIn, request: Request):
        """로그인한 지원자의 문의(내 지원 건만)."""
        acc = current_account(request)
        if acc is None:
            return need_login()
        with rt.connect() as c:
            mine = c.execute("""SELECT 1 FROM applications a JOIN applicant_accounts ac ON ac.candidate_id = a.candidate_id
                                WHERE a.application_id=%s AND ac.account_id=%s""", (b.application_id, acc["account_id"])).fetchone()
            if mine is None:
                return JSONResponse({"error": "NOT_FOUND", "detail": "내 지원 건이 아닙니다"}, status_code=404)
            try:
                return {"inquiry_id": create_inquiry(c, rt.settings, b.application_id, b.kind, b.body)}
            except InquiryError as e:
                return JSONResponse({"error": e.code, "detail": e.message}, status_code=429 if e.code == "INQUIRY_LIMIT" else 400)

    @r.get("/exam/{app_id}/info")
    def exam_info(app_id: int, _: int = Depends(invitee)):
        """응시 화면이 쓰는 값(시간·횟수는 설정·DB에서 읽는다, 화면에 적지 않음): 코딩 제한 시간, 장치 점검 횟수, 면접 시간표·문항 수."""
        pol = P.view("SELECT device_tries, retain_days FROM hiring_policy WHERE id=1")[0]
        with rt.connect() as c:
            tm = text_mode_allowed(c, app_id)
            affect_ok = bool(rt.settings.get("affect.enabled")) and bool((c.execute("SELECT agreed FROM applicant_consents WHERE application_id=%s AND kind='affect'", (app_id,)).fetchone() or (False,))[0])
            pc = c.execute("SELECT p.coding_minutes, p.coding_langs, p.announce_on FROM applications a JOIN job_postings p USING (posting_code) WHERE a.application_id=%s", (app_id,)).fetchone()
        return {"coding_minutes": pc[0], "coding_langs": pc[1], "announce_on": pc[2].isoformat() if pc[2] else None, "device_tries": pol["device_tries"], "retain_days": pol["retain_days"],
                "timing": rt.settings.get("interview.timing"), "max_items": rt.settings.get("interview.max_items"), "reconnect": rt.settings.get("interview.reconnect"),
                "heartbeat_seconds": rt.settings.get("exam.heartbeat_seconds"),
                "reenter_max": rt.settings.get("exam.reenter_max"),
                "stt": rt.stt is not None, "text_mode": tm, "text_answers": bool(test_mode or tm),    # 음성 인식 가능 · E-06 글로 답하기 허용 · 글 입력 가능
                "confirm_seconds": rt.settings.get("stt.confirm_seconds"), "max_edit_ratio": rt.settings.get("stt.max_edit_ratio"),
                "speed_test_bytes": rt.settings.get("exam.speed_test_bytes"),
                "affect": {"enabled": bool(rt.settings.get("affect.enabled")), "consent": affect_ok},
                "rtc": {"ice_servers": rt.settings.get("rtc.ice_servers"), "connect_timeout_s": rt.settings.get("rtc.connect_timeout_s")},
                "tts": {"server": bool(rt.settings.get("tts.server.enabled")), "max_wait_s": rt.settings.get("tts.max_wait_s"), "chars_per_s": rt.settings.get("tts.chars_per_s"), "max_wait_cap_s": rt.settings.get("tts.max_wait_cap_s"), "font_sizes": rt.settings.get("tts.font_sizes"), "default_size_index": rt.settings.get("tts.default_size_index")}}

    @r.get("/exam/{app_id}/problem/{slot}")
    @guarded("exam/problem")
    def exam_problem(app_id: int, slot: int, _: int = Depends(invitee)):
        return P.problem(app_id, slot)

    drafts = DraftStore(rt.settings)
    timers = TimerStore(rt.settings)

    @r.post("/exam/{app_id}/timer/start")
    def exam_timer_start(app_id: int, _: int = Depends(invitee)):
        """코딩 타이머 시작(처음 한 번만 기록). 창을 닫았다 다시 들어와도 같은 시작 시각을 돌려준다. now_ms는 서버 시계(화면이 시계 차이를 보정한다)."""
        return timers.start(app_id)

    @r.get("/exam/{app_id}/timer")
    def exam_timer(app_id: int, _: int = Depends(invitee)):
        return timers.state(app_id)

    @r.put("/exam/{app_id}/draft/{slot}")
    def exam_draft_put(app_id: int, slot: int, b: DraftIn, _: int = Depends(invitee)):
        """작성 중인 코드를 서버에 임시 보관한다(탭을 실수로 닫아도 다시 들어오면 되살린다). 제출 기록이 아니다 — 채점·점수에는 쓰이지 않는다."""
        if slot not in (1, 2, 3):
            raise HTTPException(404, "문항 번호가 맞지 않습니다")
        if len(b.code) > rt.settings.get("exam.run_max_code_chars") or len(b.note) > 1500:
            raise HTTPException(413, "코드가 너무 깁니다")
        drafts.put(app_id, slot, {"code": b.code, "lang": b.lang[:20], "note": b.note})
        return {"saved": True}

    @r.get("/exam/{app_id}/draft/{slot}")
    def exam_draft_get(app_id: int, slot: int, _: int = Depends(invitee)):
        if slot not in (1, 2, 3):
            raise HTTPException(404, "문항 번호가 맞지 않습니다")
        return drafts.get(app_id, slot) or {"code": None, "lang": "", "note": ""}

    @r.post("/exam/{app_id}/submit")
    @guarded("exam/submit")
    def exam_submit(app_id: int, b: Submit, _: int = Depends(invitee)):
        return P.submit_code(app_id, b.slot, b.lang, b.code, b.note)

    @r.post("/exam/{app_id}/submit-stream")
    def exam_submit_stream(app_id: int, b: Submit, _: int = Depends(invitee)):
        """제출(CAN-010): 채점하면서 케이스가 끝날 때마다 한 줄씩(NDJSON) 보낸다 — 화면의 케이스 게이지(n/100)가 이 줄로 채워진다.
        줄: {"total": n} → {"k": 케이스 번호, "v": 판정} × n → {"done": 결과} 또는 {"error": 코드}. 저장·판정은 /submit 과 같다(exam.submit)."""
        q: queue.Queue = queue.Queue()

        def work():
            try:
                def on_case(k, v):
                    q.put({"total": v} if k == -1 else {"k": k, "v": v})
                with rt.connect() as c:
                    q.put({"done": exam_mod.submit(c, rt.settings, app_id, b.slot, b.lang, b.code, b.note, on_case=on_case)})
            except ExamError as e:
                q.put({"error": e.code, "detail": str(e)})
            except Exception as e:                                                         # noqa: BLE001  오류 본문은 응답에 싣지 않는다
                try:
                    with rt.connect() as c:
                        record_exam_error(c, app_id, f"{type(e).__name__} · exam/submit-stream")
                except Exception:                                                          # noqa: BLE001
                    pass
                q.put({"error": "SERVER", "detail": "서버 오류로 채점하지 못했습니다. 잠시 뒤 다시 제출하거나 문의해 주세요"})
            finally:
                q.put(None)

        threading.Thread(target=work, daemon=True).start()

        def lines():
            while (item := q.get()) is not None:
                yield json.dumps(item, ensure_ascii=False) + "\n"
        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @r.post("/exam/{app_id}/run")
    @guarded("exam/run")
    def exam_run(app_id: int, b: RunSamples, _: int = Depends(invitee)):
        """예제 실행(CAN-010): 공개 예제만 돌린다. 채점·저장에 반영되지 않는다. 코드 길이와 동시 실행 수는 설정값(exam.run_*)."""
        if len(b.code) > rt.settings.get("exam.run_max_code_chars"):
            return JSONResponse({"error": "CODE_TOO_LONG", "detail": f"코드가 너무 깁니다({rt.settings.get('exam.run_max_code_chars')}자 이내)"}, status_code=400)
        if not run_gate.acquire(blocking=False):
            return JSONResponse({"error": "BUSY", "detail": "지금 실행이 몰려 있습니다. 잠시 뒤 다시 눌러 주세요"}, status_code=429)
        try:
            with rt.connect() as c:
                return exam_mod.run_samples(c, app_id, b.slot, b.lang, b.code)
        except ExamError as e:
            return JSONResponse({"error": e.code, "detail": str(e)}, status_code=409 if e.code == "NOT_ASSIGNED" else 400)
        finally:
            run_gate.release()

    @r.get("/exam/{app_id}/coding-summary")
    @guarded("exam/coding-summary")
    def exam_coding_summary(app_id: int, _: int = Depends(invitee)):
        """코딩을 마친 뒤 결과 화면: 문항별 통과 수·그룹별 통과·언어·제출 횟수. 등급·환산 점수·정답은 없다."""
        with rt.connect() as c:
            return {"items": exam_mod.result_summary(c, app_id)}

    @r.post("/exam/{app_id}/ct12-done", status_code=202)
    def ct12(app_id: int, tasks: BackgroundTasks, _: int = Depends(invitee)):
        """1·2번 끝. 3번 준비(LLM 여러 번)는 오래 걸려 뒤에서 돌리고, 화면은 ct3-status를 보며 대기 화면을 보여 준다."""
        timers.pause(app_id)                                  # 3번을 준비하는 동안 시험 시간은 멈춘다(서버가 기록)
        tasks.add_task(safe_bg("exam/ct12-done", P.finish_ct12), app_id)
        return {"accepted": True}

    @r.get("/exam/{app_id}/ct3-status")
    @guarded("exam/ct3-status")
    def ct3_status(app_id: int, _: int = Depends(invitee)):
        rows = P.view("""SELECT t.slot FROM coding_attempt t JOIN coding_session s USING (session_id)
                         WHERE s.application_id=%s AND t.slot=3""", (app_id,))
        if rows:
            timers.resume(app_id)                             # 3번이 준비되면 멈췄던 시간을 합산하고 다시 흐르게 한다(여러 번 불려도 한 번만)
        return {"ready": bool(rows)}

    @r.post("/exam/{app_id}/ct3-done")
    @guarded("exam/ct3-done")
    def ct3(app_id: int, _: int = Depends(invitee)):
        P.finish_ct3(app_id)
        return {"done": True}

    # ── 화상 ──
    @r.post("/interview/{app_id}/start")
    @guarded("interview/start")
    def interview_start(app_id: int, b: StartIn | None = None, _: int = Depends(invitee)):
        with rt.connect() as c:                                               # 세션 스냅샷(interview_session.consent_api) = 기록된 국외 전송 동의(없으면 옛 경로의 client 값)
            consent = consent_for_session(c, app_id, fallback=True if b is None else b.consent_api)
        out = clean(P.start_interview(app_id, consent_api=consent))
        tts_prefetch(out.get("question"))
        return out

    @r.post("/exam/{app_id}/device-check")
    @guarded("exam/device-check")
    def device_check(app_id: int, b: DeviceCheckIn, _: int = Depends(invitee)):
        """장치 점검 한 번을 기록한다(기존 device_check 표). 서버가 '마이크만 한도만큼 실패'를 판정해 글로 답하기(E-06)를 허용한다 — 승인 없음."""
        try:
            with rt.connect() as c:
                return record_check(c, app_id, camera=b.camera, mic=b.mic, identity=b.identity)
        except DeviceError as e:
            return JSONResponse({"error": e.code, "detail": e.message}, status_code=409)

    def tts_call(text: str) -> bytes:
        """MeloTTS 서버(안에서만)에 글을 보내 WAV를 받는다. 실패하면 예외 — 화면은 브라우저 음성으로 돌아간다. 음성은 저장하지 않는다."""
        c = rt.settings.get("tts.server")
        text = " ".join((text or "").split())
        if not c or not c.get("enabled") or not text or len(text) > c["max_chars"]:
            raise ValueError("TTS_OFF")
        resp = httpx.post(c["url"].rstrip("/") + "/synthesize", json={"text": text, "speed": c.get("speed", 1.0)}, timeout=c["timeout_s"])
        resp.raise_for_status()
        return resp.content

    def tts_prefetch(q: dict | None) -> None:
        """질문이 나오면 바로 소리를 만들어 서버 캐시에 담아 둔다(지원자가 재생을 요청할 때 기다리지 않게). 실패해도 흐름에 영향이 없다."""
        if not q or not rt.settings.get("tts.server.enabled"):
            return
        text = ((q.get("situation") + " ") if q.get("situation") else "") + (q.get("question") or "")

        def job():
            try:
                tts_call(text)
            except Exception:                                                                       # noqa: BLE001
                pass
        threading.Thread(target=job, daemon=True).start()

    @r.post("/exam/{app_id}/tts")
    def exam_tts(app_id: int, b: TtsIn, _: int = Depends(invitee)):
        """면접관 음성(E-11): 질문 글을 WAV로. 응시 링크 토큰으로만, 길이 상한은 설정(tts.server.max_chars)."""
        try:
            audio = tts_call(b.text)
        except ValueError:
            raise HTTPException(400, "읽을 수 없는 글입니다") from None
        except Exception:                                                                           # noqa: BLE001
            raise HTTPException(503, "음성을 만들지 못했습니다") from None
        return Response(content=audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @r.post("/interview/{app_id}/answer")
    @guarded("interview/answer")
    def interview_answer(app_id: int, b: Answer, _: int = Depends(invitee)):
        """글 답변(answer·timeout)은 시험 모드이거나 글로 답하기(E-06: 마이크만 한도만큼 실패)가 허용된 지원 건만 받는다. 무응답·중단 같은 글 없는 사건은 항상 받는다."""
        if b.kind in ("answer", "timeout"):
            with rt.connect() as c:
                allowed = test_mode or text_mode_allowed(c, app_id)
            if not allowed:
                raise HTTPException(403, "음성으로 답해 주세요(글로 답하기는 마이크 점검이 실패한 경우에만 쓸 수 있습니다)")
            if len(b.text.strip()) < rt.settings.get("stt.text_min_chars"):
                raise HTTPException(400, "답변을 입력해 주세요")
            ims = None if b.input_ms is None else max(0, min(int(b.input_ms), 6 * 3600 * 1000))
            return run_answer(app_id, lambda: P.answer(app_id, b.text, b.kind, source="text", input_ms=ims))
        return run_answer(app_id, lambda: P.answer(app_id, b.text, b.kind))

    @r.post("/interview/{app_id}/answer-audio")
    @guarded("interview/answer-audio")
    def interview_answer_audio(app_id: int, audio: UploadFile | None = File(None), kind: str = Form("answer"), rtc: bool = Form(False), _: int = Depends(invitee)):
        """음성 답변(IF-03): 서버 안에서 글로 바꾼다(녹음은 저장하지 않음). 말이 있으면 S2를 재개하지 않고 확인 토큰과 인식 글을 돌려준다(E-07: 지원자가 확인·수정한 뒤
        answer-confirm 으로 확정). 말소리가 없으면 silent, 변환이 안 되면 nostt 로 바로 다음 문항(FR-76)."""
        if kind not in ("answer", "timeout"):
            raise HTTPException(400, "kind는 answer 또는 timeout이어야 합니다")
        if rt.stt is None:
            raise HTTPException(503, "이 서버에서는 음성 인식을 쓸 수 없습니다")
        key = P.pending_key(app_id)
        if key is None:
            raise HTTPException(409, "지금 답을 기다리는 질문이 없습니다")
        seg = hub.take_segment(app_id)                                                          # WebRTC 로 받은 이 답변 구간(소리·영상 프레임). 연결이 없으면 None
        try:
            if rtc:                                                                             # WebRTC 로 받은 소리를 쓴다(업로드 없음)
                if seg is None:
                    raise SttError("RTC_NO_SEGMENT", "WebRTC 로 받은 답변 구간이 없습니다")
                res = rt.stt.transcribe_array(seg.audio_float())
            else:
                if audio is None:
                    raise HTTPException(400, "녹음 파일이 필요합니다")
                res = rt.stt.transcribe(audio.file.read(rt.settings.get("stt.max_audio_bytes") + 1))
        except SttError as e:
            if e.code == "STT_BUSY":
                raise HTTPException(429, e.message) from None
            stash[app_id] = seg
            return {**run_answer(app_id, lambda: P.answer(app_id, "", "nostt")), "stt": {"status": "nostt", "error": e.code}}
        stash[app_id] = seg                                                                     # 인식 글 확인이 끝나 문항이 정해질 때까지 프레임을 들고 있는다
        if res.status == "silent":
            return {**run_answer(app_id, lambda: P.answer(app_id, "", "silent")), "stt": {"status": "silent", "text": "", "seconds": round(res.seconds, 1)}}
        return {"stt": {"status": "ok", "text": res.text, "seconds": round(res.seconds, 1)},
                "confirm": {"token": signer.sign(app_id, key, kind, res.text), "seconds": rt.settings.get("stt.confirm_seconds"),
                            "max_edit_ratio": rt.settings.get("stt.max_edit_ratio")}}

    @r.post("/interview/{app_id}/answer-confirm")
    @guarded("interview/answer-confirm")
    def interview_answer_confirm(app_id: int, b: ConfirmIn, _: int = Depends(invitee)):
        """인식 글 확인·수정 확정(E-07). 서버가 토큰으로 원본을 확인하고 수정률을 계산한다. 상한(stt.max_edit_ratio)을 넘으면 거절(422)하고 고치던 글은 그대로 둔다.
        확인 시간(stt.confirm_seconds + 여유)이 지났으면 원본 그대로 확정한다. 평가는 확정한 글만 읽고 원본·수정률은 담당관 확인용 기록이다."""
        key = P.pending_key(app_id)
        if key is None:
            raise HTTPException(409, "지금 답을 기다리는 질문이 없습니다")
        try:
            d = signer.verify(b.token, app_id, key)
        except SttError as e:
            raise HTTPException(409, e.message) from None
        raw = d["r"]
        expired = time.time() - d["t"] > rt.settings.get("stt.confirm_seconds") + rt.settings.get("stt.confirm_grace_seconds")
        final, ratio = (raw, 0.0) if expired else (b.text.strip(), edit_ratio(raw, b.text))
        if ratio > rt.settings.get("stt.max_edit_ratio"):
            return JSONResponse({"error": "EDIT_TOO_LARGE", "ratio": round(ratio, 3), "max": rt.settings.get("stt.max_edit_ratio"),
                                 "detail": "인식된 글을 너무 많이 고쳤습니다. 마이크 오인식만 고쳐 주세요"}, status_code=422)
        ratio = round(ratio, 3)
        out = run_answer(app_id, lambda: P.answer(app_id, final, d["k"], source="voice", raw_text=raw, edit_ratio=ratio))
        return {**out, "stt": {"status": "ok", "text": final, "ratio": ratio, "expired": expired}}

    # ── 시험 모드 ──
    @r.post("/exam/{app_id}/speed-test")
    async def speed_test(app_id: int, request: Request, _: int = Depends(invitee)):
        """업로드 속도 점검(CAN-009): 보낸 바이트를 읽어 버리고 개수만 돌려준다(저장 안 함). 크기 상한은 설정 exam.speed_test_max_bytes."""
        mx, n = rt.settings.get("exam.speed_test_max_bytes"), 0
        async for chunk in request.stream():
            n += len(chunk)
            if n > mx:
                return JSONResponse({"error": "TOO_LARGE", "detail": "점검 데이터가 너무 큽니다"}, status_code=413)
        return {"received": n}

    if test_mode:
        @r.post("/test/login")
        def test_login(response: Response):
            """개발용 시험 계정 바로 로그인(CAN-003): 시험 모드에서만 열린다(운영 빌드에서는 이 경로가 없다). 계정이 없으면 만든다."""
            em, pw = "test@example.com", "Test!2026pw"
            with rt.connect() as c:
                try:
                    AC.signup(c, rt.settings, email=em, password=pw, name="시험 지원자", phone="010-0000-0000")
                except AC.AccountError as e:
                    if e.code != "EMAIL_TAKEN":
                        raise
                token, _exp = AC.login(c, rt.settings, email=em, password=pw)
            response.set_cookie(AC.COOKIE, token, httponly=True, samesite="lax", max_age=int(rt.settings.get("accounts.session_hours") * 3600))
            return {"ok": True}

        @r.get("/test/model-answer/{app_id}/{slot}")
        def model_answer(app_id: int, slot: int, _: int = Depends(invitee)) -> dict[str, Any]:
            from interview_app.s1.engine import problems as PR
            a = P.view("""SELECT t.problem_id FROM coding_attempt t JOIN coding_session s USING (session_id)
                          WHERE s.application_id=%s AND t.slot=%s""", (app_id, slot))
            if not a:
                raise HTTPException(404, "배정된 문제가 없습니다")
            ref = PR.get(a[0]["problem_id"])
            return {"language": "python", "code": ref["ref_python"] if ref else None}

        @r.post("/test/interview-answer/{app_id}")
        def interview_sample(app_id: int, b: SampleReq, _: int = Depends(invitee)) -> dict[str, Any]:
            """시험용 모범 답안: 이 질문에 꼬리 질문까지 이어질 만큼 잘 답한 글. 화면은 이 글을 띄워 주기만 하고 지원자가 목소리로 읽는다(글로 붙여 넣는 선택도 있다).
            어느 모델에 보낼지는 문항의 보안 등급이 정한다(라우터가 강제: tier 1·2는 온프레미스만, 공개 등급은 외부 모델 가능). 등급을 모르면 온프레미스."""
            with rt.connect() as c:
                row = None if b.item is None else c.execute("""SELECT t.min_tier FROM interview_turn t JOIN interview_session s USING (session_id)
                                                              WHERE s.application_id=%s AND t.item=%s ORDER BY s.session_id DESC LIMIT 1""", (app_id, b.item)).fetchone()
            tier = answer_tier(row[0] if row else None)
            base = ("당신은 면접 지원자입니다. 아래 면접 질문에 대한 **모범 답안**을 1인칭 구어체로 6~9문장으로 쓰세요. 질문의 모든 부분에 답하고, 구체적인 방법·절차·도구와 그렇게 정한 이유, "
                    "검토한 다른 방법과의 비교(장단점), 예외 상황 처리와 검증 방법까지 포함하세요. 숫자나 사실을 지어내지 말고, 모르는 부분은 가정이라고 밝히세요. "
                    '반드시 {"answer": "답변 글"} 형식의 JSON 한 개로만 출력하세요.' + "\n\n"
                    f"상황: {b.situation or '(없음)'}\n질문: {b.question}\n")
            for attempt in range(2):                                   # 온도 0이라 같은 글로는 같은 결과가 나온다: 다시 할 때는 문구를 바꾼다
                prompt = base if attempt == 0 else base + "\n(앞선 출력은 형식이 틀렸습니다. 다른 말 없이 " + '{"answer": "..."}' + " 하나만 출력하세요.)"
                try:
                    raw = rt.router.call(prompt, (tier,), node="S2.model_answer", consent_overseas=True, max_tokens=1500, profile=rt.settings.get("llm.s2_profile"))
                except LLMError:                                       # 외부 호출이 안 되면(키·한도) 온프레미스로
                    raw = rt.router.call(prompt, (1,), node="S2.model_answer", consent_overseas=True, max_tokens=1500)
                text = clean_sample_answer(raw)
                if text:
                    return {"text": text}
            raise HTTPException(502, "모범 답안을 만들지 못했습니다. 다시 눌러 주세요")
    return r


def create_applicant_app(rt: Runtime, *, test_mode: bool = False, pipeline: Pipeline | None = None) -> FastAPI:
    app = FastAPI(title="정돌 테크 채용 · 지원자", docs_url="/api/docs", openapi_url="/api/openapi.json")
    P = pipeline or Pipeline(rt)
    app.state.pipeline, app.state.rt, app.state.test_mode = P, rt, test_mode
    app.include_router(applicant_router(rt, P, test_mode), prefix="/api")
    install_common(app, site="applicant", site_dir="applicant", test_mode=test_mode)
    return app
