"""S3 report 노드의 저장부 (S3 TRD v0.2 7.1): final_report · final_report_ref · final_report_llm_call을 한 트랜잭션으로 넣고 applications.status를
interview → report_ready로 바꾼다(상태 변경은 이 코드 노드 한 곳, LLM 출력이 상태를 바꾸지 않는다).

- 점수는 보고서에 복사하지 않는다(뷰가 원 표 coding_result·interview_result에서 읽음).
- 넣은 뒤 고치거나 지우지 않는다(DB 트리거 REPORT_IMMUTABLE). 이미 보고서가 있으면(재개·재시도) 새로 만들지 않고 기존 report_id를 돌려준다.
- judge가 실패하면 status='delayed'(judge·결론 NULL, 수치·문항표·확인 필요만). 선택은 열려 있고 화면에 'AI 의견 없음'.
"""
from __future__ import annotations

import json

import psycopg

from interview_app.s3.judge import PROMPT_VERSION, JudgeInput, JudgeOutcome
from interview_app.s3.load import S3Input

SECTION = {"tech_strengths": "tech_strength", "tech_weaknesses": "tech_weakness", "contradictions": "contradiction"}


def _j(x) -> str:
    return json.dumps(x, ensure_ascii=False, default=str)


def save_report(conn: psycopg.Connection, inp: S3Input, checks: list[dict], outcome: JudgeOutcome, ji: JudgeInput | None,
                provider: str, model: str) -> int:
    existing = conn.execute("SELECT report_id FROM final_report WHERE application_id=%s", (inp.application_id,)).fetchone()
    if existing:
        return existing[0]
    ok = outcome.status == "ok"
    j = outcome.judge
    flags = {"flags": list(inp.flags) + outcome.flags, "excluded_tail": (ji.excluded if ji else [])}
    verify = {"dropped": outcome.result.dropped if outcome.result else [], "hold_reason": outcome.result.hold_reason if outcome.result else None}
    with conn.transaction():
        rid = conn.execute(
            """INSERT INTO final_report (application_id, interview_session_id, graph_version, corpus_version, status, checks, judge,
                 conclusion, conclusion_reason, auto_hold, verify, flags, llm_provider, llm_model, prompt_version, judge_calls)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING report_id""",
            (inp.application_id, inp.session_id, inp.graph_version, inp.corpus_version, outcome.status, _j(checks),
             _j(j.model_dump()) if ok and j else None, outcome.conclusion if ok else None, outcome.reason if ok else None,
             outcome.auto_hold if ok else False, _j(verify), _j(flags), provider, model, PROMPT_VERSION,
             min(len(outcome.calls), 3))).fetchone()[0]
        if ok and j:
            for field, section in SECTION.items():
                for i, p in enumerate(getattr(j, field), 1):
                    for n, r in enumerate(p.refs, 1):
                        conn.execute("""INSERT INTO final_report_ref (report_id, section, ord, n, src, ref_id, quote, talent_id)
                                        VALUES (%s,%s,%s,%s,%s,%s,%s,NULL)""", (rid, section, i, n, r.src, r.id, r.quote))
            for i, t in enumerate(j.nontech, 1):
                for n, r in enumerate(t.refs, 1):
                    conn.execute("""INSERT INTO final_report_ref (report_id, section, ord, n, src, ref_id, quote, talent_id)
                                    VALUES (%s,'nontech',%s,%s,%s,%s,%s,%s)""", (rid, i, n, r.src, r.id, r.quote, t.talent_id))
            for n, r in enumerate(j.conclusion_refs, 1):
                conn.execute("""INSERT INTO final_report_ref (report_id, section, ord, n, src, ref_id, quote, talent_id)
                               VALUES (%s,'conclusion',1,%s,%s,%s,%s,NULL)""", (rid, n, r.src, r.id, r.quote))
        for c in outcome.calls:
            conn.execute("""INSERT INTO final_report_llm_call (application_id, node, attempt, provider, model, min_tier, input_hash, fail_reason)
                            VALUES (%s,'judge',%s,%s,%s,%s,%s,%s)""",
                         (inp.application_id, c["attempt"], c.get("provider", provider), c.get("model", model), c.get("min_tier", 3),
                          c.get("input_hash"), c.get("fail_reason")))
        conn.execute("UPDATE applications SET status='report_ready' WHERE application_id=%s AND status='interview'", (inp.application_id,))
    return rid
