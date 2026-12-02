"""S2 화상 면접 저장: DB 0024(+0033) 표. 저장은 같은 키로 덮어써서 재개·재시도로 행이 늘지 않는다 (CLAUDE.md §1).

원본은 RDB다. 화면은 이 표들의 뷰만 읽고 체크포인트는 읽지 않는다. 지원자 답변·리포트는 개인정보라 로그·LangSmith에 남기지 않는다.
근거는 (corpus_version, chunk_id) → chunk_versions. tier 1·2 근거가 있으면 문항 min_tier ≤ 그 tier (DB 트리거 EVIDENCE_ROUTE).
"""
from __future__ import annotations

import json
from typing import Iterable

import psycopg

from interview_app.config import Settings

RECOMMEND = {"합격 추천": "recommend", "추가 면접 필요": "extra_interview", "불합격": "not_recommend"}
ROLES = ("question", "gen", "eval", "card", "talent")


def _j(x) -> str:
    return json.dumps(x, ensure_ascii=False, default=str)


def turn_depth(turn: dict, by_item: dict[int, dict] | None = None) -> int | None:
    """DB depth: main 0 · retry 0(본 질문 재질문)/1(꼬리 1 재질문) · f1 1 · f2 2 · supp = 원래 문항의 깊이. 비기술은 NULL."""
    if turn["track"] != "tech":
        return None
    k = turn["kind"]
    if k == "retry":
        return 0 if (turn.get("meta") or {}).get("retry_of", "main") == "main" else 1
    if k == "supp":
        base = (by_item or {}).get(turn.get("supp_of"))
        return turn_depth(base, by_item) if base else 0
    return {"main": 0, "f1": 1, "f2": 2}[k]


def create_session(conn: psycopg.Connection, settings: Settings, application_id: int, *, thread_id: str, corpus_version: str,
                   start_band: str, band_source: str, topic_order: list[str], consent_api: bool, q1_source: str | None) -> int:
    """지원 건당 세션 1개. 이미 있으면 그대로 돌려준다(재개). 지원 건 상태가 coding·interview여야 한다(DB 트리거)."""
    row = conn.execute("SELECT session_id FROM interview_session WHERE application_id=%s", (application_id,)).fetchone()
    if row:
        return row[0]
    snap = {k: settings.get(f"interview.{k}") for k in ("max_items", "branch", "ce_relevance_min", "nli", "band_weight_B",
                                                          "depth_weight_D", "max_path_sum", "question_max_chars", "card_bonus")}
    return conn.execute("""INSERT INTO interview_session (application_id, thread_id, graph_version, corpus_version, start_band,
                             band_source, topic_order, consent_api, q1_source, settings)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING session_id""",
                        (application_id, thread_id, settings.get("interview.graph_version"), corpus_version, start_band, band_source,
                         topic_order, consent_api, q1_source, _j(snap))).fetchone()[0]


def save_turn(conn: psycopg.Connection, session_id: int, corpus_version: str, turn: dict, *, by_item: dict[int, dict] | None = None) -> None:
    """문항 + 근거 + 평가를 한 트랜잭션으로. turn은 그래프 State의 문항 dict."""
    m = turn.get("meta") or {}
    ev = turn.get("eval") or {}
    am = turn.get("answer_meta") or {}                                  # 0037: 답변 출처·인식 원본·수정률·글 입력 시간(담당관 확인용)
    with conn.transaction():
        conn.execute("""INSERT INTO interview_turn (session_id, item, kind, track, topic, band, band_wanted, depth, retry_of,
                          retry_reason, retry_mode, supp_of, question, answer, answer_status, min_tier, jdc_id, card_ids, fallback,
                          checks, meta, answer_source, answer_raw, answer_edit_ratio, answer_input_ms)
                        VALUES (%(s)s,%(item)s,%(kind)s,%(track)s,%(topic)s,%(band)s,%(bw)s,%(depth)s,%(retry_of)s,%(rr)s,%(rm)s,
                          %(supp_of)s,%(q)s,%(a)s,%(as)s,%(tier)s,%(jdc)s,%(cards)s,%(fb)s,%(checks)s,%(meta)s,%(src)s,%(raw)s,%(ratio)s,%(ims)s)
                        ON CONFLICT (session_id, item) DO UPDATE SET answer=EXCLUDED.answer, answer_status=EXCLUDED.answer_status,
                          answer_source=EXCLUDED.answer_source, answer_raw=EXCLUDED.answer_raw, answer_edit_ratio=EXCLUDED.answer_edit_ratio,
                          answer_input_ms=EXCLUDED.answer_input_ms,
                          checks=EXCLUDED.checks, meta=EXCLUDED.meta, card_ids=EXCLUDED.card_ids, jdc_id=EXCLUDED.jdc_id,
                          question=EXCLUDED.question, min_tier=EXCLUDED.min_tier, fallback=EXCLUDED.fallback""",
                     {"s": session_id, "item": turn["item"], "kind": turn["kind"], "track": turn["track"], "topic": turn.get("topic"),
                      "band": turn.get("band") if turn["track"] == "tech" else None,
                      "bw": turn.get("band_wanted") if turn["track"] == "tech" else None,
                      "depth": turn_depth(turn, by_item),
                      "retry_of": turn.get("retry_of_item"), "rr": m.get("retry_reason") if turn["kind"] == "retry" else None,
                      "rm": m.get("retry_mode"), "supp_of": turn.get("supp_of") if turn["kind"] == "supp" else None,
                      "q": turn["question"], "a": turn.get("answer"), "as": turn.get("status_db"),
                      "tier": turn["min_tier"], "jdc": m.get("jdc_id") or None,
                      "cards": ev.get("card_ids") or [], "fb": bool(turn.get("fallback")),
                      "checks": _j({k: turn.get(k) for k in ("defense", "guard", "rag_check") if turn.get(k) is not None}),
                      "meta": _j({**m, "situation": turn.get("situation", ""), "followup": turn.get("followup")}),
                      "src": am.get("source") or "voice", "raw": am.get("raw"), "ratio": am.get("ratio"), "ims": am.get("input_ms")})
        conn.execute("DELETE FROM interview_evidence WHERE session_id=%s AND item=%s", (session_id, turn["item"]))
        for role, ids in (("question", turn.get("evidence_ids") or []), ("gen", m.get("gen_evidence_ids") or []),
                          ("eval", m.get("eval_evidence_ids") or []), ("card", ev.get("card_ids") or []),
                          ("talent", [i for i in (turn.get("evidence_ids") or []) if i.startswith("TAL-")] if turn["kind"] == "q2" else [])):
            for n, cid in enumerate(dict.fromkeys(ids), 1):
                if role == "card":                         # 카드는 문서 id(CRT-CARD-..)로 들고 다니지만 근거 표는 코퍼스 판의 청크 id만 받는다(FK) → 판에서 그 문서의 청크로 바꿔 넣는다
                    conn.execute("""INSERT INTO interview_evidence (session_id, item, role, corpus_version, chunk_id, ord)
                                    SELECT %s,%s,%s,corpus_version,chunk_id,%s FROM chunk_versions WHERE corpus_version=%s AND doc_id=%s
                                    ORDER BY chunk_id LIMIT 1 ON CONFLICT DO NOTHING""", (session_id, turn["item"], role, n, corpus_version, cid))
                    continue
                conn.execute("""INSERT INTO interview_evidence (session_id, item, role, corpus_version, chunk_id, ord)
                                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (session_id, turn["item"], role, corpus_version, cid, n))
        if ev:
            conn.execute("""INSERT INTO interview_eval (session_id, item, scores, total, parse_error, strength, weakness, comment,
                              good_quote, good_quote_valid, card_signal_met, card_signal_quote, card_signal_reason,
                              ce_answer_relevance, opinion, consistency, follow_check, evidence_quotes, eval_model, eval_prompt_version)
                            VALUES (%(s)s,%(item)s,%(scores)s,%(total)s,%(pe)s,%(st)s,%(wk)s,%(cm)s,%(gq)s,%(gqv)s,%(cs)s,%(csq)s,%(csr)s,
                              %(ce)s,%(op)s,%(co)s,%(fc)s,%(eq)s,%(em)s,%(ep)s)
                            ON CONFLICT (session_id, item) DO UPDATE SET scores=EXCLUDED.scores, total=EXCLUDED.total,
                              parse_error=EXCLUDED.parse_error, strength=EXCLUDED.strength, weakness=EXCLUDED.weakness,
                              comment=EXCLUDED.comment, good_quote=EXCLUDED.good_quote, good_quote_valid=EXCLUDED.good_quote_valid,
                              card_signal_met=EXCLUDED.card_signal_met, card_signal_quote=EXCLUDED.card_signal_quote,
                              card_signal_reason=EXCLUDED.card_signal_reason, ce_answer_relevance=EXCLUDED.ce_answer_relevance,
                              opinion=EXCLUDED.opinion, consistency=EXCLUDED.consistency, follow_check=EXCLUDED.follow_check,
                              evidence_quotes=EXCLUDED.evidence_quotes, eval_model=EXCLUDED.eval_model,
                              eval_prompt_version=EXCLUDED.eval_prompt_version""",
                         {"s": session_id, "item": turn["item"], "scores": _j(ev["scores"]) if ev.get("scores") else None,
                          "total": ev.get("total"), "pe": bool(ev.get("parse_error")), "st": ev.get("strength"), "wk": ev.get("weakness"),
                          "cm": ev.get("comment"), "gq": ev.get("good_quote"), "gqv": ev.get("good_quote_valid"),
                          "cs": ev.get("card_signal_met") if turn["track"] == "tech" else None,
                          "csq": ev.get("card_signal_quote") or None,
                          "csr": ev.get("card_signal_reason"), "ce": ev.get("ce_answer_relevance"), "op": ev.get("opinion"),
                          "co": ev.get("consistency"), "fc": ev.get("follow_check"),
                          "eq": _j({"strengths": ev.get("strengths"), "weaknesses": ev.get("weaknesses"),
                                    "quotes": ev.get("evidence_quotes")}),
                          "em": ev.get("model"), "ep": ev.get("prompt_version")})


def save_result(conn: psycopg.Connection, session_id: int, fin: dict) -> None:
    """세션 결과. 점수는 코드 계산(rules.tech_score), 리포트는 문장만. provisional이면 사유를 남긴다(DB 0033)."""
    sc, rep = fin["score"], fin.get("report") or {}
    reason = ("평가하지 못한 문항 " + ", ".join(f"{i}번" for i in sc["unmeasured"]) + " (보충 질문까지 실패)") if sc["provisional"] else None
    conn.execute("""INSERT INTO interview_result (session_id, tech_score, tech_base, card_bonus, ref_sum, score_rows, report,
                      recommendation, final_route, report_model, report_prompt_version, provisional, provisional_reason)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (session_id) DO UPDATE SET tech_score=EXCLUDED.tech_score, tech_base=EXCLUDED.tech_base,
                      card_bonus=EXCLUDED.card_bonus, ref_sum=EXCLUDED.ref_sum, score_rows=EXCLUDED.score_rows, report=EXCLUDED.report,
                      recommendation=EXCLUDED.recommendation, final_route=EXCLUDED.final_route, report_model=EXCLUDED.report_model,
                      report_prompt_version=EXCLUDED.report_prompt_version, provisional=EXCLUDED.provisional,
                      provisional_reason=EXCLUDED.provisional_reason""",
                 (session_id, sc["score"], sc["base"], sc["card_bonus"], sc["ref"], _j(sc["rows"]), _j(rep) if rep else None,
                  RECOMMEND.get(rep.get("recommendation")), fin.get("final_route"), fin.get("report_model"),
                  fin.get("report_prompt_version"), sc["provisional"], reason))


def finish_session(conn: psycopg.Connection, session_id: int, status: str, topic_order: list[str] | None = None) -> None:
    conn.execute("""UPDATE interview_session SET status=%s, ended_at=now(), topic_order=COALESCE(%s, topic_order)
                    WHERE session_id=%s""", (status, topic_order, session_id))


def log_llm_calls(conn: psycopg.Connection, session_id: int, recs: Iterable[dict]) -> int:
    """LLM 호출 감사(RAG-17: tier 1·2 호출이 외부로 간 건 v_interview_confidential_external에 0건이어야 함). 프롬프트·답변 원문은 남기지 않는다."""
    n = 0
    for r in recs:
        conn.execute("""INSERT INTO interview_llm_call (session_id, item, provider, model, min_tier, purpose, input_tokens, output_tokens,
                          latency_ms, retries, fail_reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                     (session_id, r.get("item"), r["provider"], r["model"], r["min_tier"], r["purpose"], r.get("tokens_in"),
                      r.get("tokens_out"), int(round((r.get("seconds") or 0) * 1000)), max(0, (r.get("attempt") or 1) - 1),
                      (r.get("error") or None)))
        n += 1
    return n
