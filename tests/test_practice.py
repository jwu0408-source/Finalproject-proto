"""연습용 사이트: DB·로그인 없이 뜨고, 아무것도 저장하지 않으며, 연습 문제는 실제 문제 풀과 겹치지 않고, 코드 길이·동시 실행을 막는다."""
import json
import threading

from fastapi.testclient import TestClient

from interview_app.config import load_settings
from interview_app.s1.engine import problems as PR
from interview_app.web import practice as PRA

S = load_settings()
SOLUTION = "n = int(input())\nprint(sum(map(int, input().split())))\n"


def client():
    return TestClient(PRA.create_practice_app(S))


def test_practice_app_needs_no_database_and_serves_its_own_page():
    c = client()
    assert c.get("/healthz").json()["ok"] is True
    page = c.get("/").text
    assert "연습용" in page and "정돌 테크" in page
    cfg = c.get("/api/practice/config").json()
    assert len(cfg["interview"]["questions"]) == 2 and cfg["interview"]["think_s"] and cfg["interview"]["answer_s"]
    assert set(cfg["problem"]) == {"title", "statement", "input", "output", "constraints", "samples"}


def test_practice_problem_is_not_in_the_real_problem_pool_and_cases_are_hidden():
    """연습 문제로 실제 시험 문제가 새 나가면 안 된다: 풀의 제목·지문과 겹치지 않고, 설정 응답에 비공개 케이스·정답이 없다."""
    pool = PR.all_problems().values()
    assert PRA.PROBLEM["title"] not in {p["title"] for p in pool} and PRA.PROBLEM["statement"] not in {p["statement"] for p in pool}
    body = json.dumps(client().get("/api/practice/config").json(), ensure_ascii=False)
    for c in PRA.grading_cases():
        assert c["input"][:60] not in body
    assert len(PRA.grading_cases()) == 10 and PRA.grading_cases() == PRA.grading_cases()


def test_run_samples_and_submit_grade_without_leaking_cases():
    c = client()
    r = c.post("/api/practice/run", json={"lang": "python", "code": SOLUTION}).json()
    assert [x["verdict"] for x in r["cases"]] == ["AC", "AC"]
    wrong = c.post("/api/practice/submit", json={"lang": "python", "code": "print(0)"}).json()
    assert wrong["pass"] < wrong["total"] == 10 and set(wrong) == {"pass", "total", "cnt", "groups", "error"}     # 입력·기대 출력은 돌려주지 않는다
    ok = c.post("/api/practice/submit", json={"lang": "python", "code": SOLUTION}).json()
    assert ok["pass"] == ok["total"] == 10 and ok["cnt"]["AC"] == 10
    ce = c.post("/api/practice/submit", json={"lang": "python", "code": "def ("}).json()
    assert ce["cnt"]["CE"] == 10 and ce["error"]


def test_bad_requests_are_refused_and_concurrency_is_capped(monkeypatch):
    c = client()
    assert c.post("/api/practice/run", json={"lang": "ruby", "code": "x"}).json()["error"] == "LANGUAGE_UNAVAILABLE"
    assert c.post("/api/practice/run", json={"lang": "python", "code": "   "}).json()["error"] == "CODE_EMPTY"
    assert c.post("/api/practice/submit", json={"lang": "python", "code": "x" * (S.get("practice.max_code_chars") + 1)}).json()["error"] == "CODE_TOO_LONG"
    # 동시 실행 상한: 먼저 들어온 요청이 샌드박스에서 멈춰 있는 동안 상한을 넘는 요청은 429
    started, release = threading.Event(), threading.Event()
    real = PRA.SB.judge_all

    def slow(*a, **k):
        started.set(); release.wait(10)
        return real(*a, **k)
    monkeypatch.setattr(PRA.SB, "judge_all", slow)
    results = []
    cap = S.get("practice.max_concurrent")
    ts = [threading.Thread(target=lambda: results.append(c.post("/api/practice/run", json={"lang": "python", "code": SOLUTION}).status_code)) for _ in range(cap)]
    [t.start() for t in ts]
    while sum(1 for t in ts if t.is_alive()) and not started.wait(0.05):
        pass
    import time
    time.sleep(0.3)
    extra = c.post("/api/practice/run", json={"lang": "python", "code": SOLUTION})
    release.set(); [t.join() for t in ts]
    assert extra.status_code == 429 and extra.json()["error"] == "BUSY" and results == [200] * cap


def test_practice_stt_returns_only_the_text_and_stores_nothing():
    """면접 연습의 말한 답변: 서버 안에서 글로 바꿔 돌려주기만 한다(저장 없음). 말소리 없음 silent, 변환 실패 nostt."""
    from interview_app.stt import Transcriber
    from test_stt import FakeModel, wav_bytes
    files = {"audio": ("a.wav", wav_bytes(1.0, tone=True), "audio/wav")}
    ok = TestClient(PRA.create_practice_app(S, stt=Transcriber(S, model=FakeModel(texts=("연습 답변입니다.",))))).post("/api/practice/stt", files=files).json()
    assert ok == {"status": "ok", "text": "연습 답변입니다."}
    assert TestClient(PRA.create_practice_app(S, stt=Transcriber(S, model=FakeModel(texts=())))).post("/api/practice/stt", files=files).json()["status"] == "silent"
    bad = TestClient(PRA.create_practice_app(S, stt=Transcriber(S, model=FakeModel()))).post("/api/practice/stt", files={"audio": ("a.webm", b"junk" * 50, "audio/webm")}).json()
    assert bad == {"status": "nostt", "text": "", "error": "AUDIO_DECODE"}
