"""AGENTIFY 단계 0: 규칙판 S1(코딩 3번 준비) 기준선 (코드 변경 없음, 저장·측정만).
실제 Anthropic 모델로 3번 출제를 N회 돌려 baseline/s1/에 저장하고 지표(검증 통과율·대체 문제 비율·critic 발동·3번 대기 시간)를 계산한다.
  python tools/baseline_s1.py --runs 10 [--db ...]
- 실행 i마다 지원자(T01·T02·B07 돌려쓰기) → 응시 시작 → 1·2번 제출 → ct2_done → 3번 준비 끝까지(wait_ct_end)의 시간을 잰다.
- 앞 절반은 1·2번을 모범 풀이로(전부 통과 → critic 생략), 뒤 절반은 1번에 틀린 풀이를 내서 critic이 발동할 조건을 만든다.
- 이름·연락처·링크 토큰은 저장·출력하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]

from interview_app.pipeline import Pipeline                      # noqa: E402
from interview_app.runtime import from_env                       # noqa: E402
from interview_app.s0.decide import save_decision               # noqa: E402
from interview_app.s0.ingest import ingest, split_store         # noqa: E402
from interview_app.s0.invite import issue_invite                # noqa: E402
from interview_app.s0.schemas import HrDecision                 # noqa: E402
from interview_app.s1 import agent as AG                        # noqa: E402
from interview_app.s1.engine import problems as PR              # noqa: E402

FIXTURES = ["T01_kim", "T02_lee", "B07_choi"]
WRONGS = json.loads((ROOT / "interview_app" / "s1" / "engine" / "data" / "wrong_codes.json").read_text(encoding="utf-8"))["wrongs"]


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def prepare(rt, i: int) -> str:
    raw = json.loads((ROOT / "db_lab" / "fixtures" / f"{FIXTURES[i % 3]}.json").read_text(encoding="utf-8"))
    raw["candidate_code"] = f"S1B{i}{int(time.time()) % 10**6}"
    with rt.connect() as c:
        code = f"JP-S{int(time.time() * 1000) % 10**9}"
        c.execute("CREATE TEMP TABLE _p AS SELECT * FROM job_postings WHERE posting_code=%s", (raw["posting_code"],))
        c.execute("UPDATE _p SET posting_code=%s, closed_at=NULL, closed_by=NULL, close_reason=NULL, close_at=NULL", (code,))
        c.execute("INSERT INTO job_postings SELECT * FROM _p")
        c.execute("DROP TABLE _p")
        raw["posting_code"] = code
        app = split_store(c, ingest(c, rt.settings, raw), summarizer=None, embedder=None)["application_id"]
        assert save_decision(c, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="기준선")).flag is None
        c.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        token = issue_invite(c, app, "담당관A")
        c.commit()
    return token


def run_one(rt, P: Pipeline, i: int, wrong_first: bool, low: bool = False) -> dict:
    token = prepare(rt, i)
    opened = P.open_exam(token)
    app = opened["application_id"]
    assigned = {int(k): v for k, v in opened["assigned"].items()}
    sub = {}
    for slot in (1, 2):
        pid = assigned[slot][0]
        code = PR.get(pid)["ref_python"]
        mode = "정답"
        if wrong_first and slot == 1 and WRONGS.get(pid):
            code, mode = WRONGS[pid][0]["code"], "틀린 풀이"
        r = P.submit_code(app, slot, "python", code, "기준선")
        if low:                                  # 보강: 1·2번 모두 틀린 풀이, 통과율 50% 이하가 나올 때까지 다른 틀린 풀이로 다시 낸다
            mode = "틀린 풀이(통과율 50% 이하 목표)"
            for w in (WRONGS.get(pid) or []):
                r = P.submit_code(app, slot, "python", w["code"], "기준선")
                if r["total"] and r["pass"] / r["total"] <= 0.5:
                    break
        sub[slot] = {"problem": pid, "mode": mode, "pass": r["pass"], "total": r["total"], "cnt": r["cnt"]}
    t0 = time.time()
    P.finish_ct12(app)
    wait = time.time() - t0
    st = rt.s1.get_state({"configurable": {"thread_id": f"S1-{app}"}}).values
    with rt.connect() as c:
        row = c.execute("""SELECT a.problem_id, a.assigned_reason, p.origin, p.grade FROM coding_attempt a JOIN coding_session s USING (session_id)
                           JOIN coding_problem p ON p.problem_id=a.problem_id AND p.version=a.version
                           WHERE s.application_id=%s AND a.slot=3""", (app,)).fetchone()
    steps = st.get("steps") or []
    calls = st.get("llm_calls") or []
    gen_attempts = [s for s in steps if s.get("step") == "S1.generate"]
    verifies = [s for s in steps if s.get("step") == "S1.cross_verify"]
    critic = [s for s in steps if s.get("step") == "S1.critic" and s.get("status") == "done" and "생략" not in str(s.get("detail"))]
    q3_pool = bool(row and not str(row[0]).startswith("llm-"))
    return {"i": i, "application_id": app, "assigned": assigned, "submissions": sub, "wait_seconds": round(wait, 1),
            "q3": {"problem_id": row[0] if row else None, "origin": row[2] if row else None, "grade": row[3] if row else None,
                   "reason": row[1] if row else None, "fallback_to_pool": q3_pool},
            "generate_attempts": len(gen_attempts), "verify": [{"status": v.get("status"), "detail": str(v.get("detail"))[:200]} for v in verifies],
            "critic_runs": len(critic), "llm_calls": [{"step": c.get("step"), "provider": c.get("provider"), "model": c.get("model")} for c in calls],
            "fallback_flags": st.get("fallback_flags"), "level": st.get("level"), "q3_type": st.get("q3_type"), "steps": steps,
            "agent": AG.summary(st) if st.get("ag") else None}


def metrics(runs: list[dict]) -> dict:
    n = len(runs)
    waits = sorted(r["wait_seconds"] for r in runs)
    first_pass = sum(1 for r in runs if r["verify"] and r["verify"][0]["status"] == "done")
    total_verify = sum(len(r["verify"]) for r in runs)
    passed = sum(1 for r in runs for v in r["verify"] if v["status"] == "done")
    models: dict[str, int] = {}
    for r in runs:
        for c in r["llm_calls"]:
            models[str(c["model"])] = models.get(str(c["model"]), 0) + 1
    return {"runs": n, "first_attempt_verify_pass_rate": round(first_pass / n, 3), "verify_pass_per_attempt": round(passed / total_verify, 3) if total_verify else None,
            "generate_attempts": [r["generate_attempts"] for r in runs], "fallback_to_pool_rate": round(sum(r["q3"]["fallback_to_pool"] for r in runs) / n, 3),
            "critic_runs_total": sum(r["critic_runs"] for r in runs), "critic_runs_by_run": [r["critic_runs"] for r in runs],
            "wait_seconds": [r["wait_seconds"] for r in runs], "wait_p50_s": round(statistics.median(waits), 1),
            "wait_p95_s": round(waits[int(0.95 * (n - 1))], 1), "llm_calls_per_run": [len(r["llm_calls"]) for r in runs],
            "llm_calls_by_model": models, "grades": [r["q3"]["grade"] for r in runs], "types": [r["q3_type"] for r in runs],
            **({"agent": {"rejects": [r["agent"]["rejects_count"] for r in runs], "fallbacks": [len(r["agent"]["fallbacks"]) for r in runs],
                          "rule_path_runs": sum(1 for r in runs if "agent_rule_path" in (r["fallback_flags"] or [])),
                          "agent_llm_calls": [r["agent"]["llm_calls"] for r in runs], "tool_calls": [r["agent"]["tool_calls"] for r in runs],
                          "tokens_in": [r["agent"]["tokens_in"] for r in runs], "tokens_out": [r["agent"]["tokens_out"] for r in runs],
                          "agent_llm_seconds": [r["agent"]["llm_seconds"] for r in runs]}} if all(r.get("agent") for r in runs) else {})}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="postgresql://postgres:1234@127.0.0.1:5432/postgres")
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--out", default=str(ROOT / "baseline" / "s1"))
    ap.add_argument("--low", action="store_true", help="모든 회차에서 1·2번을 통과율 50% 이하 풀이로 낸다(critic 경로 보강)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rt = from_env(models=False, db_url=a.db).open()          # S1은 임베더 없이도 돈다(검색은 DB 대체 순위)
    P = Pipeline(rt)
    runs = []
    for i in range(a.runs):
        wrong = a.low or i >= a.runs // 2
        log(f"{i + 1}/{a.runs} 시작 ({'1번 틀린 풀이' if wrong else '모범 풀이'})")
        d = run_one(rt, P, i, wrong, a.low)
        (out / f"run{i + 1}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        log(f"{i + 1}: 대기 {d['wait_seconds']}초 · 출제 {d['generate_attempts']}회 · 검증 {[v['status'] for v in d['verify']]} · critic {d['critic_runs']} · 대체 {d['q3']['fallback_to_pool']} · {d['q3']['problem_id']}")
        runs.append(d)
    m = metrics(runs)
    (out / "summary.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    log("지표: " + json.dumps(m, ensure_ascii=False))
    rt.close()


if __name__ == "__main__":
    main()
