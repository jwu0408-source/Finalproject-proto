"""S3 load (S3 종합 평가 TRD v0.2 3장): application_id 하나로 RDB만 읽는다. 체크포인트 State는 키만 갖고 내용은 여기서 다시 읽는다.
RAG(검색)는 하지 않는다. 앞 단계 기록 조회와 문서 ID 키 조회(TAL-02)만. 점수·깊이는 다시 계산하지 않는다.

빠진 단계(결시·맥락 평가 실패 등)는 멈추지 않고 None/빈 목록 + flags(`missing:...`)로 남긴다.
이력서는 가린 글만 읽는다(masking.resume_tech_for_judge). 감정 표(interview_affect*)는 이 파일이 읽지 않는다 — 감정 값을 바꿔도 judge input_hash가 같아야 한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import psycopg

from interview_app.s0.lab import masking

EVAL_COLS = ("scores", "total", "parse_error", "opinion", "consistency", "follow_check", "evidence_quotes", "ce_answer_relevance")


@dataclass
class S3Input:
    application_id: int
    posting_code: str
    session_id: int
    corpus_version: str
    graph_version: str
    screening: dict | None
    resume: dict                                   # masking.resume_tech_for_judge 결과 {rows, text, banned}
    handoff: dict | None
    coding: dict | None
    turns: list[dict]
    result: dict | None                            # interview_result (tech_score·S2 recommendation·provisional)
    talent: list[dict]                             # TAL-02 항목·행동지표 (키 조회, tier 0)
    gate: dict                                     # {"pass": bool, "coding_min": ..., "coding_grade": ..., "q3": ..., "tech": ...}
    flags: list[str] = field(default_factory=list)


def _screening(conn, app: int):
    row = conn.execute("""SELECT conclusion_display, detail_conclusion, detail_conclusion_reason, strength_summary, award_cert_opinion,
                                 project_fit, latest_decision, decided_by, verify_status
                          FROM v_screening_display WHERE application_id=%s ORDER BY evaluation_id DESC LIMIT 1""", (app,)).fetchone()
    if row is None:
        return None
    cols = ["conclusion_display", "conclusion", "conclusion_reason", "strength_summary", "award_cert_opinion", "project_fit",
            "decision", "decided_by", "verify_status"]
    out = dict(zip(cols, row))
    notes = conn.execute("SELECT note FROM screening_filters WHERE application_id=%s AND note IS NOT NULL", (app,)).fetchall()
    out["filter_notes"] = [n[0] for n in notes]
    ov = conn.execute("""SELECT e.rationale FROM screening_evaluations e WHERE e.application_id=%s ORDER BY evaluation_id DESC LIMIT 1""",
                      (app,)).fetchone()
    out["overall"] = ov[0] if ov else None
    out["labels"] = [{"requirement_id": r, "label": l} for r, l in conn.execute(
        """SELECT l.requirement_id, l.label FROM screening_labels l JOIN screening_evaluations e USING (evaluation_id)
           WHERE e.application_id=%s AND e.evaluation_id=(SELECT max(evaluation_id) FROM screening_evaluations WHERE application_id=%s)
           ORDER BY l.requirement_id""", (app, app))]
    return out


def _coding(conn, app: int):
    sess = conn.execute("SELECT session_id FROM coding_session WHERE application_id=%s", (app,)).fetchone()
    if sess is None:
        return None
    sid = sess[0]
    res = conn.execute("""SELECT q1_partial, q2_partial, q3_partial, q3_scaled, q3_base_grade, q3_grade, upgrade_reason, interview_band,
                                 weakness_summary, critic_ran, critic_reason, fallback_flags, no_doc_evidence
                          FROM coding_result WHERE session_id=%s""", (sid,)).fetchone()
    if res is None:
        return None
    keys = ["q1", "q2", "q3_partial", "q3_scaled", "base_grade", "grade", "upgrade", "band", "weakness_summary", "critic_ran",
            "critic_reason", "fallback_flags", "no_doc_evidence"]
    out = dict(zip(keys, res))
    out["slots"] = {}
    for slot, pid, ver, typ, grade, att in conn.execute(
            """SELECT a.slot, a.problem_id, a.version, p.type, p.grade, a.attempt_id FROM coding_attempt a JOIN coding_problem p USING (problem_id, version)
               WHERE a.session_id=%s ORDER BY a.slot""", (sid,)):
        rv = conn.execute("SELECT quality_eval, rubric_opinions, summary, explain_opinion, q3_status FROM coding_review WHERE attempt_id=%s", (att,)).fetchone()
        sub = conn.execute("""SELECT language, partial_score, note_suspect FROM coding_submission WHERE attempt_id=%s
                              ORDER BY submission_id DESC LIMIT 1""", (att,)).fetchone()
        out["slots"][slot] = {"algo_type": typ, "grade": grade, "partial": float(sub[1]) if sub and sub[1] is not None else None,
                              "language": sub[0] if sub else None, "note_suspect": bool(sub[2]) if sub else False,
                              "quality": (rv[0] if rv else None), "rubric": (rv[1] if rv else None), "summary": (rv[2] if rv else None),
                              "explain": (rv[3] if rv else None), "q3_status": (rv[4] if rv else None)}
    return out


def _turns(conn, session_id: int) -> list[dict]:
    rows = conn.execute("""SELECT t.item, t.kind, t.track, t.topic, t.band, t.depth, t.question, t.answer, t.answer_status, t.min_tier,
                                  t.jdc_id, t.fallback, t.meta, t.checks, e.scores, e.total, e.parse_error, e.opinion, e.consistency,
                                  e.follow_check, e.evidence_quotes, e.ce_answer_relevance, t.supp_of, t.retry_of, t.retry_reason
                           FROM interview_turn t LEFT JOIN interview_eval e USING (session_id, item)
                           WHERE t.session_id=%s ORDER BY t.item""", (session_id,)).fetchall()
    keys = ["item", "kind", "track", "topic", "band", "depth", "question", "answer", "answer_status", "min_tier", "jdc_id", "fallback",
            "meta", "checks", "scores", "total", "parse_error", "opinion", "consistency", "follow_check", "points", "ce", "supp_of",
            "retry_of", "retry_reason"]
    out = []
    for r in rows:
        t = dict(zip(keys, r))
        t["situation"] = (t["meta"] or {}).get("situation", "")
        ev = conn.execute("""SELECT chunk_id, v.tier FROM interview_evidence i JOIN chunk_versions v USING (corpus_version, chunk_id)
                             WHERE i.session_id=%s AND i.item=%s AND i.role IN ('question','gen','eval')""", (session_id, t["item"])).fetchall()
        t["evidence"] = [{"chunk_id": c, "tier": tier} for c, tier in ev]
        t["forbid"] = sorted({w for (c,) in conn.execute(
            """SELECT unnest(forbid) FROM doc_chunks WHERE chunk_id = ANY(%s)""", ([e["chunk_id"] for e in t["evidence"]],)) for w in [c]}) \
            if t["evidence"] else []
        out.append(t)
    return out


def _talent(conn, corpus_version: str) -> list[dict]:
    out = []
    for cid, heading, text in conn.execute(
            """SELECT chunk_id, heading, chunk_text FROM chunk_versions WHERE corpus_version=%s AND doc_id='TAL-02' ORDER BY chunk_id""",
            (corpus_version,)):
        out.append({"talent_id": cid.split("#", 1)[-1], "name": heading, "text": text})
    return out


def _gate(conn, app: int, coding: dict | None, result: dict | None) -> dict:
    """gate (코딩 3번 ≥ 3번 배정 문제 등급별 기준, 화상 tech_score ≥ gate_tech). 기준값은 DB에서만 읽는다(gate_coding_by_grade·hiring_policy).
    점수나 등급이 없으면 미충족."""
    tech_min = float(conn.execute("SELECT gate_tech FROM hiring_policy").fetchone()[0])
    slot3 = ((coding or {}).get("slots") or {}).get(3) or {}
    grade = slot3.get("grade")
    row = conn.execute("SELECT min_q3 FROM gate_coding_by_grade WHERE grade=%s", (grade,)).fetchone() if grade else None
    cmin = float(row[0]) if row else None
    q3 = (coding or {}).get("q3_scaled")
    q3 = float(q3) if q3 is not None else None
    tech = (result or {}).get("tech_score")
    tech = float(tech) if tech is not None else None
    ok = bool(cmin is not None and q3 is not None and tech is not None and q3 >= cmin and tech >= tech_min)
    return {"pass": ok, "coding_min": cmin, "coding_grade": grade, "q3": q3, "tech": tech, "tech_min": tech_min}


def load(conn: psycopg.Connection, application_id: int) -> S3Input:
    app = conn.execute("""SELECT a.posting_code, s.session_id, s.corpus_version, s.graph_version FROM applications a
                          JOIN interview_session s USING (application_id) WHERE a.application_id=%s""", (application_id,)).fetchone()
    if app is None:
        raise LookupError(f"application {application_id}: 화상 세션이 없습니다(응시 전)")
    posting, sid, cv, gv = app
    flags: list[str] = []
    with conn.cursor() as cur:
        resume = masking.resume_tech_for_judge(cur, application_id)
    screening = _screening(conn, application_id)
    if screening is None:
        flags.append("missing:screening")
    coding = _coding(conn, application_id)
    if coding is None:
        flags.append("missing:coding")
    h = conn.execute("SELECT weak_value, weak_basis, check_in_list FROM handoff WHERE application_id=%s", (application_id,)).fetchone()
    handoff = {"weak_value": h[0], "weak_basis": h[1], "check_in_list": h[2]} if h else None
    if handoff is None:
        flags.append("missing:handoff")
    turns = _turns(conn, sid)
    r = conn.execute("""SELECT tech_score, recommendation, provisional, provisional_reason, score_rows FROM interview_result WHERE session_id=%s""",
                     (sid,)).fetchone()
    result = dict(zip(["tech_score", "recommendation", "provisional", "provisional_reason", "score_rows"], r)) if r else None
    if result is None:
        flags.append("missing:interview_result")
    elif result["tech_score"] is not None:
        result["tech_score"] = float(result["tech_score"])
    if result and result["provisional"]:
        flags.append("provisional")
    return S3Input(application_id, posting, sid, cv, gv, screening, resume, handoff, coding, turns, result, _talent(conn, cv),
                   _gate(conn, application_id, coding, result), flags)
