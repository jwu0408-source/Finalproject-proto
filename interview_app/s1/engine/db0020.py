"""[복사본(fix23): ProjectNewLab coding_lab/app/db0020.py. 원본은 그대로, 이 파일만 고친다]
coding_lab 기록 → DB 0020 행 (11-10 DB 세션 「코딩 저장 0020」 칸 대응표).

coding_lab은 실험판이라 SQLite에 JSON으로 쌓고, 운영 DB(Postgres 0020)에 넣을 때 이 모듈이 칸 이름을 맞춘다.
앱 안의 변수 이름(level 등)은 그대로 두고, 저장으로 나가는 이름만 바꾼다 (한 곳에서만 바꿔 오류를 줄임).

대응 (DB 문서 표 그대로):
  level                         → coding_problem.grade
  verify.wrongs[i] (순번 i)      → coding_wrong_code.wrong_id = 'i', kind = minor·major (3번 대체 문제는 NULL)
  케이스 kills [0, 1]            → coding_case.kills = ['0', '1']
  채점 표본 100개(seed·해시)      → coding_case in_grading_set = true 100행 (+ generator)
  3번 related·S1 호출·HyDE 판     → coding_result.related_doc_ids·s1_llm_calls·hyde_variant (응시별)
  critic 판정                    → coding_result.critic_*
  관리자 화면 기록                → coding_result.s1_trace (문서는 섹션 ID·순위·RRF만, 본문 없음)
  weakness_summary, 면접 밴드      → coding_result.weakness_summary·interview_band
모르는 값은 추측하지 않는다: origin 표기를 모르면 DB0020Error로 멈춘다.
"""
from __future__ import annotations

import time

from . import prompts
from . import problems as PR

PROBLEM_VERSION = 1             # coding_lab 문제는 판본이 하나뿐
SCORE_TABLE_VERSION = "CT-24 v1"  # 시작 점수 L5 60 · L4 45 · L3 30 · L2 15 · L1 0 + 40 × 3번 부분 점수
PREP_CAP = 6                    # 3번 준비 LLM 호출 상한 (마무리 3번 리뷰 제외)

# origin (11-10 계정주): 사람이 고친 수집본 = collected, AI 작성기가 고친 수집본 = ai_revised,
# AI가 유형으로 새로 씀 = ai_written, 3번 즉석 출제 = ai_live.
# 11-10 15:1x 계정주: 문제 생성은 API가 처리(사람 손 없음) → 기존 21문제 = ai_written, collected는 쓰지 않음.
ORIGIN_PREFIX = {"유형 기반 자체 작성": "ai_written", "AI 즉석 출제": "ai_live"}
AUTO_APPROVER = "system:auto"     # 11-10 계정주: 검증 통과 → 자동 승인. 사람은 사후 확인만(문제 있으면 retired)


class DB0020Error(ValueError):
    """DB 칸에 넣을 수 없는 값 → 적재를 멈춘다 (조용히 넘어가지 않음)."""


def origin_key(P: dict) -> str:
    if P.get("origin_key"):
        return P["origin_key"]
    o = str(P.get("origin") or "")
    for pre, key in ORIGIN_PREFIX.items():
        if o.startswith(pre):
            return key
    raise DB0020Error(f"{P.get('id')}: 모르는 origin 표기 {o!r}")


# ---------------- 문제 ----------------
def problem_rows(P: dict, wrong_codes: dict | None = None) -> dict:
    """문제 1개 → coding_problem 1행 + coding_wrong_code + coding_case(채점 표본 100행).
    wrong_codes: {pid: [{code, ...}, ...]} (eval/wrong_codes.json 형식). 오답 코드 원문이 없으면 code=None으로 두고 missing에 적는다."""
    pid, live = P["id"], origin_key(P) == "ai_live"
    if P.get("level") not in PR.TIER:
        raise DB0020Error(f"{pid}: level={P.get('level')!r} — grade는 L1~L5")
    prob = {
        "problem_id": pid, "version": PROBLEM_VERSION, "slot": P["slot"], "grade": P["level"], "type": P["type"], "mode": P["mode"],
        "origin": origin_key(P), "status": P.get("status") or "approved",
        "title": P.get("title"), "statement": P.get("statement"), "input_desc": P.get("input"), "output_desc": P.get("output"),
        "constraints": P.get("constraints"), "samples": P.get("samples"),
        "answer_java": P.get("ref_java"), "answer_python": P.get("ref_python"), "brute_force": P.get("brute"),
        "generator": P.get("gen"), "checker": P.get("validator"),
        "java_call": P.get("java_call"), "java_sig": PR.java_sig(P) if P.get("mode") == "func" else None,
        "time_limit_ms": {"python": P["limit_ms"], "java": P["limit_ms"]},   # coding_lab은 언어 공통 한 값
        "prompt_version": prompts.PROMPT_VERSION if live else None,
        "source_doc_ids": list(P.get("source_doc_ids") or []),
        "validated_at": P.get("validated_at"),
        # 문제 풀(1·2번·3번 대체)은 검증 통과분만 들어 있음 → 자동 승인. 3번 즉석분은 validated 그대로 배정(0020)
        "approved_by": None if live else AUTO_APPROVER,
    }
    wr = (P.get("verify") or {}).get("wrongs") or []
    codes = (wrong_codes or {}).get(pid) or []
    if live:
        codes = [{"code": c} if isinstance(c, str) else c for c in (P.get("wrongs_code") or [])]
        wr = wr or [{"name": f"오답 {i}"} for i in range(len(codes))]
    wrongs, missing = [], []
    for i, w in enumerate(wr):
        kind = w.get("kind")
        if kind not in (None, "minor", "major"):
            raise DB0020Error(f"{pid} 오답 {i}: kind={kind!r} — minor·major만")
        code = codes[i].get("code") if i < len(codes) and isinstance(codes[i], dict) else None
        if code is None:
            missing.append(str(i))
        wrongs.append({"problem_id": pid, "version": PROBLEM_VERSION, "wrong_id": str(i), "name": w.get("name"), "kind": kind,
                       "language": "python", "code": code})
    cases = []
    seeds = [c.get("seed") for c in (P.get("cases") or [])]       # 1·2번·3번 대체: 케이스마다 생성 시드
    for k, c in enumerate(PR.cases(pid) if not P.get("_cases") else P["_cases"]):
        inp, exp, size, kills = c["input"], c["expected"], c["size"], c.get("kills") or []
        if size not in (1, 2, 3, 4, 5):
            raise DB0020Error(f"{pid} 케이스 {k}: size={size!r} — 그룹 1~5")
        cases.append({"problem_id": pid, "version": PROBLEM_VERSION, "case_no": k, "size_group": size, "input": inp, "expected": exp,
                      "is_sample": False, "in_grading_set": True, "kills": [str(x) for x in kills],
                      "seed": seeds[k] if k < len(seeds) else None})
    return {"coding_problem": prob, "coding_wrong_code": wrongs, "coding_case": cases, "missing_wrong_code": missing}


# ---------------- 응시 ----------------
def _review_row(slot: int, q: dict | None, status: str | None) -> dict | None:
    if not q and not status:
        return None
    q = q or {}
    rubric = {k: q[k] for k in ("readability", "complexity", "edge", "idiom") if q.get(k)}
    return {"slot": slot, "rubric_opinions": rubric, "quality_eval": q.get("skill"), "explain_opinion": q.get("explain"),
            "q3_status": status, "prompt_version": prompts.PROMPT_VERSION}


def attempt_rows(a: dict, submissions: list[dict] | None = None) -> dict:
    """응시 1건(db.get_attempt 결과) → coding_session·coding_attempt·coding_submission·coding_review·coding_result 행.
    application_id는 coding_lab에 없어 수험번호(no)를 application_ref로 둔다 (적재 때 지원 건 ID로 바꿈)."""
    d, sid = a["data"], a["sid"]
    s, fin, res = d.get("s1") or {}, d.get("final") or {}, d.get("res") or {}
    q3_pid = (s.get("q3_problem") or {}).get("id") if s.get("q3_source") == "llm" else s.get("q3_pid")
    pids = {1: d["q"]["1"], 2: d["q"]["2"], 3: q3_pid}
    session = {"session_ref": sid, "application_ref": a["no"], "graph_thread_id": sid, "started_at": a["created"],
               "ended_at": fin.get("finished")}
    attempts = []
    for slot in (1, 2, 3):
        if not pids[slot]:
            continue
        r = res.get(str(slot)) or {}
        reason = s.get("type_reason") if slot == 3 else "문제 풀 무작위 (1·2번 유형 겹침 없음)"
        attempts.append({"session_ref": sid, "slot": slot, "problem_id": pids[slot], "version": PROBLEM_VERSION,
                         "language": None if r.get("skipped") else r.get("lang"), "assigned_reason": reason})
    subs = []
    for x in submissions or []:
        g = x["grade"] if isinstance(x["grade"], dict) else __import__("json").loads(x["grade"])
        subs.append({"session_ref": sid, "slot": x["slot"], "submitted_at": x["at"], "language": x["lang"], "code": x.get("code"),
                     "note": x.get("note"), "case_verdicts": {"verdicts": g.get("verdicts")}, "group_scores": g.get("groups"),
                     "partial_score": g.get("partial")})
    rv = s.get("review") or {}
    r3 = fin.get("review_q3")
    q3_status = None if not pids[3] else ("q3_error" if isinstance(r3, dict) and r3.get("error") else
                                          "done" if r3 else "q3_pending" if a["status"] == "finalizing" else None)
    reviews = [x for x in (_review_row(1, rv.get("q1"), None), _review_row(2, rv.get("q2"), None),
                           _review_row(3, (r3 or {}).get("q3") if isinstance(r3, dict) else None, q3_status)) if x]
    for x in reviews:
        x["session_ref"] = sid
    calls = [c for c in (s.get("llm_calls") or []) if c.get("step") != "S1.finalize"]
    if len(calls) > PREP_CAP:
        raise DB0020Error(f"{sid}: 3번 준비 LLM 호출 {len(calls)}회 — 상한 {PREP_CAP}")
    ck = s.get("critic_check") or {}
    rt = s.get("retrieval") or {}
    top3 = [{"id": x.get("id"), "kind": x.get("kind"), "types": x.get("types"), "dense_rank": x.get("dense_rank"),
             "bm25_rank": x.get("bm25_rank"), "rrf": x.get("rrf")} for x in (rt.get("candidates") or [])[:3]]
    p = lambda i: (res.get(i) or {}).get("partial")  # noqa
    result = {
        "session_ref": sid, "q1_partial": p("1"), "q2_partial": p("2"),
        "q3_base_grade": s.get("base_level"), "q3_grade": s.get("level"), "upgrade_reason": s.get("boost"),
        "q3_partial": fin.get("q3_partial"), "q3_scaled": fin.get("q3score"), "score_table_version": SCORE_TABLE_VERSION,
        "fallback_flags": list(s.get("fallback_flags") or []),
        "related_doc_ids": [],                        # 출제 입력 B안(tier 3) 미구현 → 빈 값
        "s1_llm_calls": len(calls) if s else None, "hyde_variant": s.get("hyde_variant"),
        "critic_ran": ck.get("run"), "critic_reason": ck.get("reason"), "critic_overlap_types": ck.get("overlap"),
        "critic_wrong_types": ck.get("wrong_types"), "unit_code_gap_types": ck.get("needs_unit_types"),
        "critic_compare": {"used": ck.get("rule"), "combos": ck.get("combos")} if ck else None,
        "review_summary": rv.get("summary"),          # 1·2번 구조화 요약 (HyDE 입력) — DB 칸 위치 확인 필요
        "weakness_summary": fin.get("weakness_summary"), "interview_band": fin.get("band"),
        "s1_trace": {"hyde": s.get("hyde"), "query": rt.get("query"), "corpus_version": rt.get("corpus_version"), "top3": top3, "q3_type": s.get("q3_type"),
                     "type_reason": s.get("type_reason"), "gen_attempts": s.get("gen_attempts"), "verify_errors": s.get("verify_errors"),
                     "llm_calls": s.get("llm_calls"), "steps": s.get("steps")} if s else None,
    }
    out = {"coding_session": session, "coding_attempt": attempts, "coding_submission": subs, "coding_review": reviews, "coding_result": result}
    if s.get("q3_source") == "llm" and s.get("q3_problem"):
        out["q3_problem"] = problem_rows(s["q3_problem"])   # 3번 즉석 출제분 (origin = ai_live, status = validated)
    return out


def mark_live_validated(q3: dict) -> dict:
    """3번 즉석 출제분: 교차 검증을 통과한 뒤에만 부른다 → 문제 표에 validated로 넣을 값."""
    return dict(q3, origin_key="ai_live", status="validated", validated_at=time.time())
