"""화면 점검 (실행 중인 서버: 지원자 http://127.0.0.1:8765 시험 모드, 관리자 http://127.0.0.1:8766): 지원자를 개발 DB에 하나 준비하고(외부 LLM 호출 없음) 브라우저로 화면을 찍는다.
  python tools/ui_check.py --out <폴더> [--db ...] [--base http://127.0.0.1:8765] [--admin http://127.0.0.1:8766]
찍는 화면: 홈 · 지원 · 관리자 7개(공고·지원자·서류 결정·코딩·AI 면접·최종·설정) · 응시 안내 · 코딩(1번)·채점 결과 · 장치 점검 · 면접 안내 · (--live) 3번 준비 대기 · 화상.
3번 준비와 화상은 서버가 실제 Anthropic·온프레미스 모델을 부르므로 --live일 때만 한다. 이름·연락처·링크 토큰은 출력하지 않는다.
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]

from playwright.sync_api import sync_playwright   # noqa: E402

from interview_app.config import load_settings    # noqa: E402
from interview_app.db import connect              # noqa: E402
from interview_app.s0.decide import save_decision  # noqa: E402
from interview_app.s0.ingest import ingest, split_store  # noqa: E402
from interview_app.s0.schemas import HrDecision   # noqa: E402

import http.cookiejar  # noqa: E402

STAFF_EMAIL, STAFF_PASSWORD = os.environ.get("STAFF_EMAIL", "qa@jeongdol.com"), os.environ.get("STAFF_PASSWORD", "DevStaff!2026")     # 개발 DB 점검용 담당관 계정
_jar = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))                              # 담당관 세션 쿠키를 들고 있는다


def post(base, path, body=None, headers=None):
    if not any(c.name == "ad_session" for c in _jar):                                                        # 처음 한 번 로그인
        lr = urllib.request.Request(base + "/api/auth/login", data=json.dumps({"email": STAFF_EMAIL, "password": STAFF_PASSWORD}).encode(), method="POST", headers={"Content-Type": "application/json"})
        _opener.open(lr).read()
    req = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(), method="POST", headers={"Content-Type": "application/json", **(headers or {})})
    return json.loads(_opener.open(req).read())


def prepare(db, base):
    """fixtures T01 → 새 지원 건 → 1차 통과(사람 결정) → 코딩 대기 → 응시 안내. 반환: (application_id, 토큰)."""
    S = load_settings()
    raw = json.loads(next((ROOT / "db_lab" / "fixtures").glob("T01_*.json")).read_text(encoding="utf-8"))
    raw["candidate_code"] = f"UI{abs(hash(str(Path(db)))) % 10**6}{int(__import__('time').time()) % 10**5}"
    with connect(db) as c:
        checked = ingest(c, S, raw)
        res = split_store(c, checked, summarizer=None, embedder=None)
        app = res["application_id"]
        assert save_decision(c, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="화면 점검")).flag is None
        c.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        c.commit()
    return app, post(base, f"/api/invite/{app}")["token"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--db", default="postgresql://postgres:1234@127.0.0.1:5432/postgres")
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--admin", default="http://127.0.0.1:8766")
    ap.add_argument("--live", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    app, token = prepare(a.db, a.admin)
    print("준비된 지원 건", app)
    errors = []
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])      # 가짜 카메라·마이크
        pg = b.new_page(viewport={"width": 1280, "height": 900})
        pg.on("pageerror", lambda e: errors.append(str(e)[:200]))
        pg.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)

        def shot(name, full=False):
            pg.screenshot(path=str(out / f"{name}.png"), full_page=full)
            print("찍음", name)

        pg.goto(a.base + "/")
        pg.wait_for_selector(".card")
        shot("01-home", full=True)
        em = f"ui{int(__import__('time').time())}@example.com"                                    # accounts.apply_requires_login: 가입·로그인 뒤에 지원 화면
        pg.goto(a.base + "/#/signup")
        pg.wait_for_selector("#agree")
        pg.fill("#e", em); pg.fill("#n", "점검 지원자"); pg.fill("#ph", "010-1234-5678"); pg.fill("#pw", "Passw0rd!"); pg.fill("#pw2", "Passw0rd!"); pg.check("#agree")
        pg.click("#go")
        pg.wait_for_selector("h2:has-text('로그인')")
        pg.fill("#e", em); pg.fill("#pw", "Passw0rd!"); pg.click("#go")
        pg.wait_for_selector("#acct a[href='#/me']")
        pg.goto(a.base + "/#/apply/JP-BE-01")
        pg.wait_for_selector("#go")
        shot("02-apply")
        pg.goto(a.admin + "/")
        pg.evaluate("localStorage.setItem('adm_posting', 'JP-BE-01')")
        pg.fill("#em", STAFF_EMAIL); pg.fill("#pw", STAFF_PASSWORD); pg.click("#go"); pg.wait_for_selector("#nav a")                        # 담당관 로그인
        for n, (route, name) in enumerate([("", "공고"), ("applicants", "지원자"), ("documents", "서류결정"), ("coding", "코딩"), ("ai", "AI면접"), ("final", "최종"), ("settings", "설정")], start=3):
            pg.goto(a.admin + f"/#/{route}")
            pg.reload()
            pg.wait_for_selector("table, .card")
            pg.wait_for_timeout(600)
            shot(f"{n:02d}-admin-{name}", full=True)
        pg.evaluate("sessionStorage.clear()")
        pg.goto(a.base + f"/#/exam?token={token}")
        pg.wait_for_selector("#go")
        shot("10-guide")
        pg.click("#go")
        pg.wait_for_selector(".coding")
        shot("11-coding-1")
        pg.click("#model")
        pg.wait_for_function("document.querySelector('#code').value.length > 150")      # 모범 답안이 채워진 뒤 제출
        pg.click("#submit")
        pg.wait_for_selector("#res .squares .sq.AC", timeout=60000)
        pg.wait_for_timeout(3000)
        shot("12-coding-graded")
        pg.evaluate("const e = JSON.parse(sessionStorage.getItem('exam')); e.step = 'precheck'; sessionStorage.setItem('exam', JSON.stringify(e))")
        pg.reload()
        pg.wait_for_selector("#run")
        pg.click("#run")
        pg.wait_for_selector(".msg.ok", timeout=20000)
        for i in ("#c-audio", "#c-ai", "#c-api"):
            pg.check(i)
        shot("13-precheck")
        pg.click("#next")
        pg.wait_for_selector("#go")
        shot("14-ready")
        pg.evaluate("const e = JSON.parse(sessionStorage.getItem('exam')); e.step = 'coding'; sessionStorage.setItem('exam', JSON.stringify(e))")
        pg.reload()
        pg.wait_for_selector(".coding")
        if a.live:
            pg.click(".tabs button[data-s='2']")
            pg.wait_for_selector(".tabs button.on[data-s='2']")      # 2번 화면으로 바뀐 뒤에 진행(이전 화면을 누르지 않게)
            pg.wait_for_selector("#model")
            pg.click("#model")
            pg.wait_for_function("document.querySelector('#code').value.length > 150")
            pg.click("#submit")
            pg.wait_for_selector("#res .squares .sq.AC", timeout=60000)
            pg.wait_for_timeout(3000)
            pg.once("dialog", lambda d: d.accept())
            pg.click("#next")
            pg.wait_for_selector(".spin")
            shot("15-wait-q3")
            pg.wait_for_selector(".coding", timeout=900000)
            pg.click("#model") if pg.query_selector("#model") else None
            shot("16-coding-3")
        b.close()
    print("브라우저 오류:", errors or "없음")


if __name__ == "__main__":
    main()
