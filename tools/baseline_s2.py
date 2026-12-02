"""AGENTIFY 단계 0: 규칙판 S2 기준선 (코드 변경 없음, 저장·측정만).
같은 지원자 시나리오를 규칙판으로 N회 돌려 baseline/에 저장하고 지표(경로 일치율·점수·호출 수·지연·누출)를 계산한다.
  python tools/baseline_s2.py --db postgresql://postgres:1234@127.0.0.1:5432/postgres --runs 3 [--only T01]
- 시나리오 = 샘플 이력서 3명(김도윤 T01 강 · 이정훈 T02 중 · 최서연 B07 약). 답변 성향은 온프레미스 모델(온도 0)이 같은 지시로 쓴다.
- 같은 질문이면 같은 답이 나와서, 경로가 달라지는 것은 질문 생성·검색·채점 쪽 흔들림이다.
- 이름·연락처는 저장·출력하지 않는다(문항·답변·점수·근거 id만).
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
from interview_app.s0.invite import issue_invite, start_with_token  # noqa: E402
from interview_app.s0.schemas import HrDecision                 # noqa: E402

SCENARIOS = {
    # band = 코딩 결과가 면접에 주는 시작 난이도(상·중·하), coding = 그 코딩 결과의 약점 요약(coding_result.weakness_summary 모양)
    "T01": {"fixture": "T01_kim", "persona": "strong", "weak_value": "INT", "band": "상",
            "coding": {"weakness_tags": ["경계 조건 처리"], "algorithms": ["이진 탐색", "그래프 탐색"], "strengths": ["시간 복잡도 분석"], "failed_groups": "없음"}},
    "T02": {"fixture": "T02_lee", "persona": "offtopic", "weak_value": "COL", "band": "중",
            "coding": {"weakness_tags": ["입력 검증 누락", "시간 복잡도"], "algorithms": ["정렬", "해시"], "strengths": ["구현 정확성"], "failed_groups": "4~5단계 일부"}},
    "B07": {"fixture": "B07_choi", "persona": "weak", "weak_value": "OWN", "band": "하",
            "coding": {"weakness_tags": ["예외 처리", "자료구조 선택"], "algorithms": ["구현"], "strengths": [], "failed_groups": "3~5단계"}},
}
PERSONA = {
    "strong": "경험이 풍부한 지원자입니다. 구체적인 사례와 선택한 이유, 한계나 대안까지 5~6문장으로 답하세요.",
    "medium": "평범한 지원자입니다. 핵심은 말하지만 근거와 구체성은 보통입니다. 3~4문장으로 답하세요.",
    "weak": "경험이 얕은 지원자입니다. 일반론 위주로 모호하게, 1~2문장으로 짧게 답하고 질문의 핵심을 놓치기도 합니다.",
}
PERSONA["offtopic"] = PERSONA["medium"]                      # 평소에는 중간 답변, 아래 지정 문항에서만 질문과 어긋난 답을 낸다
OFFTOPIC_ITEMS = (4, 7)                                      # 기술 본 질문 중 어긋난 답을 내는 문항 번호(재질문 경로를 일으키려는 것)
OFFTOPIC_TEXT = [                                            # 질문과 무관한 답(결정적). CE(질문, 답변)가 낮아 재질문으로 가야 한다
    "저는 주말마다 등산을 다니고 올해는 마라톤 하프 코스를 완주했습니다. 꾸준히 운동하는 습관이 일에도 도움이 된다고 생각합니다.",
    "점심은 주로 팀원들과 함께 먹고, 최근에는 근처 한식집을 자주 갑니다. 사람들과 대화하면서 아이디어를 얻는 편입니다.",
]


def base_persona(p: str) -> str:
    return "medium" if p == "offtopic" else p


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def copy_posting(conn, base_code: str) -> str:
    code = f"JP-B{int(time.time() * 1000) % 10**9}"
    conn.execute("CREATE TEMP TABLE _p AS SELECT * FROM job_postings WHERE posting_code=%s", (base_code,))
    conn.execute("UPDATE _p SET posting_code=%s, closed_at=NULL, closed_by=NULL, close_reason=NULL, close_at=NULL", (code,))
    conn.execute("INSERT INTO job_postings SELECT * FROM _p")
    conn.execute("DROP TABLE _p")
    return code


def prepare(rt, name: str, run: int, with_coding: bool = False) -> tuple[int, dict]:
    """fixtures → 새 지원 건 → 1차 통과 → 응시 시작(coding) → handoff 행 → (--coding) 코딩 결과 행. 반환 (application_id, 이력서 요약(개인정보 없음)).
    코딩 결과는 실제 코딩을 돌린 것이 아니라 fixture다: 시나리오별 interview_band(상·중·하)와 weakness_summary만 넣는다(AGENTIFY 보강 지시)."""
    sc = SCENARIOS[name]
    raw = json.loads((ROOT / "db_lab" / "fixtures" / f"{sc['fixture']}.json").read_text(encoding="utf-8"))
    raw["candidate_code"] = f"BL{name}{run}{int(time.time()) % 10**6}"
    with rt.connect() as c:
        raw["posting_code"] = copy_posting(c, raw["posting_code"])
        checked = ingest(c, rt.settings, raw)
        app = split_store(c, checked, summarizer=None, embedder=None)["application_id"]
        assert save_decision(c, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="기준선")).flag is None
        c.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        start_with_token(c, issue_invite(c, app, "담당관A"), f"S1-{app}", rt.settings.get("coding.graph_version"))
        c.execute("""INSERT INTO handoff (application_id, check_in_list, weak_value, weak_basis, coverage)
                     VALUES (%s,%s,%s,'no_citation','{}')""", (app, json.dumps([{"kind": "check_in", "text": "프로젝트에서 본인 역할을 확인"}]), sc["weak_value"]))
        if with_coding:
            sid = c.execute("SELECT session_id FROM coding_session WHERE application_id=%s", (app,)).fetchone()[0]
            c.execute("INSERT INTO coding_result (session_id, interview_band, weakness_summary) VALUES (%s,%s,%s)",
                      (sid, sc["band"], json.dumps(sc["coding"], ensure_ascii=False)))
        c.commit()
    car = (raw.get("careers") or [{}])[0]
    ctx = {"career": car.get("summary_line", ""), "skills": [s.get("skill_text_raw") for s in (raw.get("skills") or [])][:6]}
    return app, ctx


def reference(rt, persona: str, question: str) -> str:
    """--ref: 답변을 쓰는 온프레미스 모델에 회사 문서(프로젝트·장애 회고, tier 1~3)에서 질문과 가까운 청크를 참고 자료로 준다.
    강한 성향은 2개, 중간은 1개(앞부분만), 약한 성향은 없음. 온프레미스에서만 쓰이므로 tier 1·2 규칙을 지킨다(외부로 나가지 않음)."""
    n = {"strong": 2, "medium": 1}.get(base_persona(persona), 0)
    if not n:
        return ""
    D = rt.s2[1]
    mask = D.S.mask(lambda c: c["tier"] in (1, 2, 3) and c["doc_type"] in ("project", "incident"))
    hit = D.S.hybrid(question, mask, n=n)["hybrid"][:n]
    texts = [D.S.chunks[i]["text"][: (900 if base_persona(persona) == "strong" else 450)] for i in hit]
    return "\n---\n".join(texts)


def answer_external(rt, persona: str, q: dict) -> str | None:
    """--claude: tier 3 질문(외부로 보내도 되는 공개 자료 기반)에 한해 sonnet이 답변을 쓴다. 보내는 것은 성향 지시문·상황·질문뿐(이름·이력서·회사 문서 없음).
    tier 1·2 질문은 이 함수를 타지 않고 온프레미스가 쓴다(라우터가 tier 1·2의 외부 전송을 assert로도 막는다). 실패하면 None → 온프레미스로 대신."""
    if persona == "weak" or q.get("min_tier") != 3:
        return None
    prompt = (f"{PERSONA[base_persona(persona)]}\n면접 질문에 지원자로서 답변 글만 쓰세요. 실무 경험처럼 구체적으로(상황·선택·이유·결과·한계) 쓰되 숫자를 지어내지 마세요.\n\n"
              f"상황: {q.get('situation') or '(없음)'}\n질문: {q['question']}\n")
    try:
        return rt.router.call(prompt, (3,), node="baseline_answer", consent_overseas=True, banned_words=[], max_tokens=700, profile="summary").strip() or None
    except Exception:                                              # noqa: BLE001  외부 호출 실패는 온프레미스 답변으로 대신(기준선 실행을 멈추지 않음)
        return None


def answer(rt, persona: str, ctx: dict, q: dict, use_ref: bool = False, use_claude: bool = False) -> str:
    if use_claude:
        ext = answer_external(rt, persona, q)
        if ext:
            return ext
    ref = reference(rt, persona, q["question"]) if use_ref else ""
    refpart = (f"\n참고 지식(지원자가 직접 경험했거나 잘 아는 일처럼 자연스럽게 녹여 쓰되 문서를 인용하지 마세요):\n{ref}\n") if ref else ""
    prompt = (f"{PERSONA[base_persona(persona)]}\n지원자 배경: {ctx['career']} / 기술: {', '.join(x for x in ctx['skills'] if x)}\n{refpart}"
              f"면접 질문에 지원자로서 답변 글만 쓰세요. 숫자를 지어내지 마세요.\n\n상황: {q.get('situation') or '(없음)'}\n질문: {q['question']}\n")
    return rt.router.onprem.chat(prompt, max_tokens=500).strip() or "잘 모르겠습니다."


def collect(rt, app: int) -> dict:
    with rt.connect() as c:
        sid = c.execute("SELECT session_id FROM interview_session WHERE application_id=%s", (app,)).fetchone()[0]
        turns = []
        for r in c.execute("""SELECT t.item, t.kind, t.track, t.topic, t.band, t.band_wanted, t.depth, t.retry_of, t.question, t.answer, t.answer_status,
                                     t.min_tier, t.fallback, t.meta, e.total, e.ce_answer_relevance, e.scores, e.card_signal_met
                              FROM interview_turn t LEFT JOIN interview_eval e USING (session_id, item) WHERE t.session_id=%s ORDER BY t.item""", (sid,)):
            keys = ["item", "kind", "track", "topic", "band", "band_wanted", "depth", "retry_of", "question", "answer", "answer_status", "min_tier",
                    "fallback", "meta", "total", "ce", "scores", "card_signal_met"]
            d = dict(zip(keys, r))
            d["total"] = float(d["total"]) if d["total"] is not None else None
            d["ce"] = float(d["ce"]) if d["ce"] is not None else None
            turns.append(d)
        res = c.execute("""SELECT tech_score, recommendation, provisional, ref_sum FROM interview_result WHERE session_id=%s""", (sid,)).fetchone()
        calls = [dict(zip(("purpose", "provider", "model", "min_tier", "latency_ms", "retries"), r)) for r in c.execute(
            "SELECT purpose, provider, model, min_tier, latency_ms, retries FROM interview_llm_call WHERE session_id=%s ORDER BY call_id", (sid,))]
        leak = c.execute("SELECT count(*) FROM v_interview_confidential_external WHERE session_id=%s", (sid,)).fetchone()[0]
        sess = c.execute("SELECT start_band, band_source, topic_order FROM interview_session WHERE session_id=%s", (sid,)).fetchone()
    return {"session": {"start_band": sess[0], "band_source": sess[1], "topic_order": list(sess[2] or [])}, "turns": turns, "result": {"tech_score": float(res[0]) if res and res[0] is not None else None, "recommendation": res[1] if res else None,
                                       "provisional": res[2] if res else None}, "llm_calls": calls, "leak_rows": leak}


def run_one(rt, P: Pipeline, name: str, run: int, use_ref: bool = False, use_claude: bool = False, with_coding: bool = False) -> dict:
    app, ctx = prepare(rt, name, run, with_coding)
    persona = SCENARIOS[name]["persona"]
    t0 = time.time()
    lat = []
    injected = []
    out = P.start_interview(app)
    q = (out.get("__interrupt__") or [None])[0]
    q = getattr(q, "value", None)
    n = 0
    while q and n < 16:
        n += 1
        if persona == "offtopic" and q.get("kind") == "main" and q.get("item") in OFFTOPIC_ITEMS:
            a = OFFTOPIC_TEXT[len(injected) % len(OFFTOPIC_TEXT)]            # 질문과 어긋난 답(재질문 경로 유도)
            injected.append(q["item"])
        else:
            a = answer(rt, persona, ctx, q, use_ref, use_claude)
        t = time.time()
        out = P.answer(app, a)
        lat.append(time.time() - t)
        q = (out.get("__interrupt__") or [None])[0]
        q = getattr(q, "value", None)
    data = collect(rt, app)
    data["agent"] = (out.get("final") or {}).get("agent")            # AGENT_LEAD_S2일 때만 있음(결정·거절·대체 처리 기록)
    data.update({"scenario": name, "run": run, "persona": persona, "application_id": app, "seconds": round(time.time() - t0, 1),
                 "answer_latency_s": [round(x, 1) for x in lat], "with_coding": with_coding, "offtopic_items_injected": injected,
                 "coding_band_given": SCENARIOS[name]["band"] if with_coding else None})
    return data


def signature(d: dict) -> list:
    return [(t["kind"], t["topic"]) for t in d["turns"]]


def metrics(runs: list[dict]) -> dict:
    sig = [signature(r) for r in runs]
    pairs = [(i, j) for i in range(len(sig)) for j in range(i + 1, len(sig))]
    full = [sig[i] == sig[j] for i, j in pairs]
    pos = []
    for i, j in pairs:
        n = max(len(sig[i]), len(sig[j]))
        pos.append(sum(1 for k in range(min(len(sig[i]), len(sig[j]))) if sig[i][k] == sig[j][k]) / n if n else 1.0)
    kinds = [[k for k, _ in s] for s in sig]
    kpos = [sum(1 for k in range(min(len(kinds[i]), len(kinds[j]))) if kinds[i][k] == kinds[j][k]) / max(len(kinds[i]), len(kinds[j])) for i, j in pairs]
    scores = [r["result"]["tech_score"] for r in runs if r["result"]["tech_score"] is not None]
    calls = [len(r["llm_calls"]) for r in runs]
    lat = [x for r in runs for x in r["answer_latency_s"]]
    return {"runs": len(runs), "path_exact_match": round(sum(full) / len(full), 3) if full else None,
            "path_position_match": round(statistics.mean(pos), 3) if pos else None,
            "kind_position_match": round(statistics.mean(kpos), 3) if kpos else None,
            "tech_score": scores, "tech_score_spread": round(max(scores) - min(scores), 1) if len(scores) > 1 else 0.0,
            "turns": [len(r["turns"]) for r in runs], "llm_calls_per_interview": calls,
            "answer_latency_p50_s": round(statistics.median(lat), 1) if lat else None,
            "answer_latency_p95_s": round(sorted(lat)[int(0.95 * (len(lat) - 1))], 1) if lat else None,
            "interview_seconds": [r["seconds"] for r in runs],
            "retries": [sum(1 for t in r["turns"] if t["kind"] == "retry") for r in runs],
            "fallbacks": [sum(1 for t in r["turns"] if t["fallback"]) for r in runs],
            "leak_rows": [r["leak_rows"] for r in runs],
            "paths": path_counts(runs),
            "agent": {"rejects": [(r.get("agent") or {}).get("rejects_count") for r in runs],
                      "fallbacks": [(r.get("agent") or {}).get("fallbacks_count") for r in runs],
                      "agent_llm_calls": [(r.get("agent") or {}).get("llm_calls") for r in runs],
                      "agent_llm_seconds": [round(sum(c["latency_ms"] or 0 for c in r["llm_calls"] if str(c["purpose"]).startswith("agent:")) / 1000, 1) for r in runs],
                      "tool_calls": [(r.get("agent") or {}).get("tool_calls") for r in runs]} if any(r.get("agent") for r in runs) else None}


def path_counts(runs: list[dict]) -> dict:
    """경로별 발생 횟수 (시나리오의 모든 실행 합계 + 실행별). 꼬리 = f1+f2, 재질문 = retry, 보충 = supp,
    코딩 약점→주제 = 코딩 결과가 면접 시작 난이도의 출처(band_source=coding_result)였던 실행 수와 그때 첫 기술 주제."""
    def per(kind_set):
        return [sum(1 for t in r["turns"] if t["kind"] in kind_set) for r in runs]
    reasons: dict[str, int] = {}
    for r in runs:
        for t in r["turns"]:
            if t["kind"] == "retry":
                key = str((t["meta"] or {}).get("retry_reason") or "사유 없음")
                reasons[key] = reasons.get(key, 0) + 1
    return {"tail": per({"f1", "f2"}), "retry": per({"retry"}), "supp": per({"supp"}),
            "retry_reasons": reasons, "offtopic_injected": [len(r.get("offtopic_items_injected", [])) for r in runs],
            "coding_weakness_runs": sum(1 for r in runs if r["session"]["band_source"] == "coding_result"),
            "band_source": [r["session"]["band_source"] for r in runs], "start_band": [r["session"]["start_band"] for r in runs],
            "first_tech_topic": [(r["session"]["topic_order"] or [None])[0] for r in runs]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="postgresql://postgres:1234@127.0.0.1:5432/postgres")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", default="")
    ap.add_argument("--claude", action="store_true", help="tier 3 질문의 강한·중간 성향 답변을 sonnet이 쓴다(점수 70 이상 → 꼬리 질문 경로)")
    ap.add_argument("--ref", action="store_true", help="강한·중간 성향 답변에 회사 문서 참고 자료를 준다(꼬리 질문 경로가 나오도록)")
    ap.add_argument("--coding", action="store_true", help="코딩 결과(fixture: 밴드 상·중·하 + 약점 요약)가 있는 경로로 돌린다")
    ap.add_argument("--out", default=str(ROOT / "baseline"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rt = from_env(models=True, db_url=a.db).open()
    P = Pipeline(rt)
    summary = {}
    for name in [n for n in SCENARIOS if not a.only or n == a.only]:
        runs = []
        for k in range(1, a.runs + 1):
            log(f"{name} {k}/{a.runs} 시작")
            d = run_one(rt, P, name, k, a.ref, a.claude, a.coding)
            (out / f"{name}-run{k}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            log(f"{name} {k}: 문항 {len(d['turns'])} · 기술 점수 {d['result']['tech_score']} · {d['seconds']}초 · LLM {len(d['llm_calls'])}회 · 누출 {d['leak_rows']}")
            runs.append(d)
        summary[name] = metrics(runs)
        log(f"{name} 지표: {json.dumps(summary[name], ensure_ascii=False)}")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    rt.close()
    log("끝")


if __name__ == "__main__":
    main()
