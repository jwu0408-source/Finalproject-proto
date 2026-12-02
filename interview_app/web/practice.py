"""연습용 사이트 (정돌 테크 · 화면 기능 사항: '연습용 도 하나 따로 만들것', 96_extra_features E-05).

지원자·관리자 사이트와 다른 세 번째 FastAPI 앱이다. 아무것도 저장하지 않는다:
- DB·체크포인트·LLM·로그인이 없다(Runtime을 만들지 않는다). 점수·결과·기록·지원 상태와 무관하다.
- 코딩 연습: 이 파일의 연습 문제 하나(실제 문제 풀과 다른 문제, 풀의 문제를 연습에 쓰면 시험 문제가 새 나간다)를 같은 샌드박스로 채점한다.
  '예제 실행'(공개 예제만)과 '제출 채점'(비공개 케이스 포함, 통과 수·그룹별만 돌려준다).
- 면접 연습: 고정 질문 2개와 시간표(생각 → 답변)는 settings practice 에서 읽고, 화면이 혼자 진행한다. 말한 답변은 `/practice/stt` 로 글로 바꿔 화면에만 보여 준다
  (변환은 이 서버 안에서, 녹음·글은 저장하지 않는다. 모델은 처음 쓸 때 올린다).
- 신뢰할 수 없는 코드를 돌리므로 코드 길이와 동시 실행 수를 설정값으로 막는다(settings practice).
"""
from __future__ import annotations

import random
import threading
from functools import lru_cache

from fastapi import APIRouter, FastAPI, File, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from interview_app.config import Settings, load_settings
from interview_app.s1.engine import sandbox as SB
from interview_app.stt import SttError, Transcriber
from interview_app.web.common import install_common

PROBLEM = {
    "title": "연습 문제 · 정수의 합",
    "statement": "정수 N개가 주어집니다. 모든 수의 합을 출력하세요.\n\n연습용 문제입니다. 채점 결과는 어디에도 저장되지 않습니다.",
    "input": "첫째 줄에 정수 N이 주어집니다.\n둘째 줄에 공백으로 구분된 정수 N개가 주어집니다.",
    "output": "N개 정수의 합을 한 줄에 출력합니다.",
    "constraints": "1 ≤ N ≤ 100000, 각 수의 절댓값은 1000000 이하",
    "samples": [{"input": "3\n1 2 3\n", "output": "6"}, {"input": "4\n-5 10 -3 8\n", "output": "10"}],
}
SIZES = (1, 1, 2, 2, 3, 3, 4, 4, 5, 5)                      # 크기 그룹(채점 그룹별 통과 수 표시용)
LENGTH = {1: 1, 2: 5, 3: 100, 4: 5000, 5: 100000}


def _expected(text: str) -> str:
    return str(sum(int(x) for x in text.split("\n")[1].split()))


@lru_cache(maxsize=1)
def grading_cases() -> tuple:
    rng = random.Random(20261113)                           # 고정 시드: 매번 같은 케이스
    out = []
    for size in SIZES:
        n = LENGTH[size]
        s = f"{n}\n{' '.join(str(rng.randint(-10**6, 10**6)) for _ in range(n))}\n"
        out.append({"input": s, "expected": _expected(s), "size": size})
    return tuple(out)


def sample_cases() -> list[dict]:
    return [{"input": s["input"], "expected": s["output"], "size": 1} for s in PROBLEM["samples"]]


class RunIn(BaseModel):
    lang: str
    code: str


def practice_router(settings: Settings, stt: Transcriber | None = None) -> APIRouter:
    r = APIRouter()
    tr = stt or Transcriber(settings)
    cfg = lambda k: settings.get(f"practice.{k}")                                          # noqa: E731
    gate = threading.BoundedSemaphore(cfg("max_concurrent"))                              # 동시에 돌리는 코드 수 상한

    def refuse(body: RunIn):
        if body.lang not in ("python", "java"):
            return JSONResponse({"error": "LANGUAGE_UNAVAILABLE", "detail": "Python 3 또는 Java만 쓸 수 있습니다"}, status_code=400)
        if not body.code.strip():
            return JSONResponse({"error": "CODE_EMPTY", "detail": "코드를 입력해 주세요"}, status_code=400)
        if len(body.code) > cfg("max_code_chars"):
            return JSONResponse({"error": "CODE_TOO_LONG", "detail": f"코드는 {cfg('max_code_chars')}자 이내로 작성해 주세요"}, status_code=400)
        return None

    def locked(fn):
        if not gate.acquire(blocking=False):
            return JSONResponse({"error": "BUSY", "detail": "지금 연습 채점이 몰려 있습니다. 잠시 뒤 다시 시도해 주세요"}, status_code=429)
        try:
            return fn()
        finally:
            gate.release()

    @r.get("/practice/config")
    def config():
        iv = cfg("interview")
        return {"problem": PROBLEM, "interview": {"questions": iv["questions"], "think_s": iv["think_s"], "answer_s": iv["answer_s"]},
                "max_code_chars": cfg("max_code_chars"), "stt": True, "notice": "연습용입니다. 점수·결과·답변·코드는 저장되지 않으며 전형과 무관합니다."}

    @r.post("/practice/stt")
    def speech_to_text(audio: UploadFile = File(...)):
        """면접 연습의 말한 답변을 글로. 저장하지 않고 글만 돌려준다. status: ok | silent(말소리 없음) | nostt(변환 실패)."""
        try:
            res = tr.transcribe(audio.file.read(settings.get("stt.max_audio_bytes") + 1))
        except SttError as e:
            return JSONResponse({"status": "nostt", "text": "", "error": e.code}, status_code=429 if e.code == "STT_BUSY" else 200)
        return {"status": res.status, "text": res.text}

    @r.post("/practice/run")
    def run(b: RunIn):
        """예제 실행: 공개 예제만. 입력·기대 출력·실제 출력·판정을 돌려준다."""
        bad = refuse(b)
        if bad:
            return bad

        def work():
            cases = sample_cases()
            res = SB.judge_all(b.lang, b.code, "stdin", cases, cfg("limit_ms"))
            return {"cases": [{"input": c["input"], "expected": c["expected"], "verdict": x["v"], "out": x.get("out", ""), "error": (x.get("err") or "")[:600] or None}
                              for c, x in zip(cases, res["cases"])]}
        return locked(work)

    @r.post("/practice/submit")
    def submit(b: RunIn):
        """제출 채점: 비공개 케이스 포함. 통과 수·판정별 개수·그룹별만 돌려준다(입력·기대 출력은 보내지 않는다)."""
        bad = refuse(b)
        if bad:
            return bad

        def work():
            g = SB.judge_all(b.lang, b.code, "stdin", list(grading_cases()), cfg("limit_ms"))["grade"]
            return {"pass": g["pass"], "total": g["total"], "cnt": g["cnt"], "groups": g["groups"], "error": g.get("firstErr")}
        return locked(work)

    return r


def create_practice_app(settings: Settings | None = None, stt: Transcriber | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(title="정돌 테크 · 연습용", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.include_router(practice_router(settings, stt), prefix="/api")
    install_common(app, site="practice", site_dir="practice")
    return app
