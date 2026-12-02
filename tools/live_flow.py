"""실제 구성 전체 점검 (한 명): PDF 접수 → 1차(AI 평가) → 결정 → 안내 → 코딩 1·2·3 → 화상 → S3 보고서 → 공고 마감·순위 → 최종 결정.
서버(tools/serve.py --test-mode, 모델 켠 채)가 떠 있어야 한다. 외부 Anthropic·온프레미스 Ollama·bge-m3·NLI를 실제로 쓴다.
  python tools/live_flow.py --pdf 이력서_김도윤_v0.3_수정본.pdf [--base http://127.0.0.1:8765] [--admin http://127.0.0.1:8766] [--db ...]
지원자 사이트(--base)에서 가입·로그인한 뒤 지원하고(accounts.apply_requires_login), 담당관 일은 관리자 사이트(--admin)의 /api/... 로 한다.
이름·연락처·링크 토큰은 출력하지 않는다. 단계마다 걸린 시간과 요약만 낸다.
"""
import argparse
import sys
import os
import time
import urllib.parse
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]

STAFF = urllib.parse.quote("담당관A")
T0 = time.time()


def log(msg):
    print(f"[{time.time() - T0:6.0f}s] {msg}", flush=True)


def new_posting(db):
    """개발 DB에 공고 복사본을 하나 만든다(다른 시험 지원자와 섞이지 않게)."""
    import psycopg
    code = f"JP-L{int(time.time()) % 10**8}"
    with psycopg.connect(db) as c:
        c.execute("CREATE TEMP TABLE _p AS SELECT * FROM job_postings WHERE posting_code='JP-BE-01'")
        c.execute("UPDATE _p SET posting_code=%s, closed_at=NULL, closed_by=NULL, close_reason=NULL, close_at=NULL", (code,))
        c.execute("INSERT INTO job_postings SELECT * FROM _p")
        c.commit()
    return code


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--admin", default="http://127.0.0.1:8766")
    ap.add_argument("--db", default="postgresql://postgres:1234@127.0.0.1:5432/postgres")
    ap.add_argument("--max-turns", type=int, default=14)
    a = ap.parse_args()
    cl = httpx.Client(base_url=a.base, timeout=None)
    ad = httpx.Client(base_url=a.admin, timeout=None)
    se, sp = os.environ.get("STAFF_EMAIL", "qa@jeongdol.com"), os.environ.get("STAFF_PASSWORD", "DevStaff!2026")           # 개발 DB 점검용 담당관 계정(tools/staff_account.py 로 만든 것)
    assert ad.post("/api/auth/login", json={"email": se, "password": sp}).status_code == 200, "담당관 로그인 실패(STAFF_EMAIL·STAFF_PASSWORD 확인)"
    H = {}
    posting = new_posting(a.db)
    log(f"공고 {posting} 준비")

    em = f"live{int(time.time())}@example.com"                                                       # 가입 → 로그인(쿠키는 cl 이 들고 있는다)
    assert cl.post("/api/account/signup", json={"email": em, "password": "Passw0rd!", "name": "점검 지원자", "phone": "010-1234-5678", "agree": True}).status_code == 200
    assert cl.post("/api/account/login", json={"email": em, "password": "Passw0rd!"}).status_code == 200
    r = cl.post("/api/apply", data={"posting_code": posting, "consent_overseas": "true"}, files={"file": ("resume.pdf", Path(a.pdf).read_bytes(), "application/pdf")})
    j = r.json()
    log(f"접수 {r.status_code} application_id={j.get('application_id')} 보완 요청 {len(j.get('issues', []))}건 {[i['code'] for i in j.get('issues', [])][:5]}")
    if not j.get("application_id"):
        return 1
    app = j["application_id"]

    r = ad.post(f"/api/screening/{app}/start", headers=H)
    log(f"1차 AI 평가 {r.status_code} flags={r.json().get('flags')}")
    v = ad.get(f"/api/screening/{app}", headers=H).json()
    if v:
        row = v[0]
        log("AI 평가 결론: " + str(row.get("conclusion_display")) + " | 사유: " + str(row.get("detail_conclusion_reason"))[:80])
    r = ad.post(f"/api/screening/{app}/decision", headers=H, json={"decision": "pass", "reason": "실제 점검"})
    log(f"담당관 결정(통과) {r.json()}")

    tok = ad.post(f"/api/invite/{app}", headers=H).json()["token"]
    T = {"X-Invite-Token": tok}
    o = cl.post("/api/exam/open", json={"token": tok}).json()
    log(f"코딩 시작 배정 {o.get('assigned')}")
    for slot in (1, 2):
        ans = cl.get(f"/api/test/model-answer/{app}/{slot}", headers=T).json()
        res = cl.post(f"/api/exam/{app}/submit", headers=T, json={"slot": slot, "lang": "python", "code": ans["code"], "note": "시험 모범 답안"}).json()
        log(f"{slot}번 채점 {res.get('pass')}/{res.get('total')} {res.get('cnt')}")
    cl.post(f"/api/exam/{app}/ct12-done", headers=T)
    log("3번 문제 준비 시작 (오래 걸림)")
    t = time.time()
    while not cl.get(f"/api/exam/{app}/ct3-status", headers=T).json().get("ready"):
        time.sleep(15)
        if time.time() - t > 3000:
            log("3번 준비가 50분을 넘김")
            return 2
    p3 = cl.get(f"/api/exam/{app}/problem/3", headers=T).json()
    log(f"3번 준비 완료 ({time.time() - t:.0f}초): {p3.get('title')}")
    cl.post(f"/api/exam/{app}/ct3-done", headers=T)          # 3번은 시험에서 제출 없이 넘김(0점 처리 경로)

    q = cl.post(f"/api/interview/{app}/start", headers=T).json().get("question")
    n = 0
    while q and n < a.max_turns:
        n += 1
        s = cl.post(f"/api/test/interview-answer/{app}", headers=T, json={"question": q["question"], "situation": q.get("situation") or ""}).json()["text"]
        log(f"화상 {q['item']}/{q['total']} [{q['kind_name']}] 질문 {len(q['question'])}자 · 답변 {len(s)}자")
        q = cl.post(f"/api/interview/{app}/answer", headers=T, json={"text": s}).json().get("question")
    log(f"화상 종료 (문항 {n}개 진행)")

    r = ad.post(f"/api/evaluate/{app}", headers=H).json()
    log(f"S3 보고서 {r}")
    rep = ad.get(f"/api/report/{app}", headers=H).json()
    if rep:
        x = rep[0]
        log("AI 추천: " + str(x.get("conclusion_display")) + " | 코딩 3번 " + str(x.get("coding_q3_score")) + " | 화상 기술 " + str(x.get("tech_score")))
    ad.post(f"/api/postings/{posting}/close", headers=H, json={"reason": "점검 마감"})
    r = ad.post(f"/api/postings/{posting}/rank", headers=H).json()
    log(f"순위 처리 {r}")
    rk = ad.get(f"/api/postings/{posting}/ranking", headers=H).json()
    log("평가 목록: " + str([(x["rank_in_posting"], x["conclusion_display"], x["rank_source"], x["preliminary"]) for x in rk]))
    if rep:
        d = ad.post(f"/api/postings/{posting}/decision", headers=H, json={"decision": "pass", "reason": "실제 점검", "report_id": rep[0]["report_id"]}).json()
        log(f"최종 결정 {d}")
    log("끝")
    return 0


if __name__ == "__main__":
    sys.exit(main())
