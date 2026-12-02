"""1단계 하드 필터 (DB TRD, 11-09 0019). 판정은 SQL 뷰 v_hard_filter 한 곳에서 한다. LLM은 쓰지 않는다.

  python -m load.screen            # status='submitted' 전부
규칙
  coding_lang   : 지원자 '기술내역'의 Python·Java ⊇ 공고 required_langs (공고 언어 전부 보유, 결정 6)
  career_months : 관련(IT) 경력 개월이 공고 범위 안. 미판정 경력 때문에 SQL로 못 정하면 review
결과 (11-09 18:02 계정주: 자동 탈락 없음)
  상태는 바꾸지 않는다(submitted 그대로). 맞지 않으면 screening_filters.passed = false + note에 비고:
    언어  → "필수 요건 없음: java" (공고 필수 언어 중 없는 것)
    경력  → "관련 경력 12개월 — 공고 범위 24~59개월과 다름"
    review → passed = NULL, note "미판정 경력 N건 M개월 — 면접관 확인"
  1차 합격·불합격은 담당관 결정(screening_decisions, 0017).
"""
from __future__ import annotations

import argparse
import json

from interview_app.db import connect

PASSED = {"pass": True, "fail": False, "review": None}


def posting_range(lo: int, hi: int | None) -> str:
    return f"{lo}개월 이상" if hi is None else f"{lo}~{hi}개월"


def notes(row: dict) -> dict[str, str | None]:
    missing = [l for l in row["required_langs"] if l not in (row["langs"] or [])]
    lang = f"필수 요건 없음: {', '.join(missing)}" if missing else None
    st = row["months_status"]
    if st == "fail":
        career = (f"관련 경력 {row['relevant_months']}개월 — 공고 범위 "
                  f"{posting_range(row['min_relevant_months'], row['max_relevant_months'])}과 다름")
    elif st == "review":
        career = f"미판정 경력 {row['unjudged_careers']}건 {row['unjudged_months']}개월 — 면접관 확인"
    else:
        career = None
    return {"coding_lang": lang, "career_months": career}


def run(conn, application_id: int | None = None) -> list[dict]:     # 우리 쪽 추가: 지원 건 하나만 돌릴 수 있게
    out = []
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("""SELECT h.application_id, c.candidate_code, h.posting_code, h.required_langs, h.langs, h.lang_ok,
                              h.relevant_months, h.total_months, h.unjudged_careers, h.unjudged_months,
                              h.months_status, h.career_band, p.min_relevant_months, p.max_relevant_months
                       FROM v_hard_filter h
                       JOIN applications a USING (application_id) JOIN candidates c USING (candidate_id)
                       JOIN job_postings p ON p.posting_code = h.posting_code
                       WHERE a.status='submitted' AND (%s::bigint IS NULL OR a.application_id = %s)
                       ORDER BY c.candidate_code, h.posting_code""", (application_id, application_id))
        cols = [d.name for d in cur.description]
        for row in [dict(zip(cols, r)) for r in cur.fetchall()]:
            note = notes(row)
            filters = {
                "coding_lang": (row["lang_ok"], {"required": row["required_langs"], "applicant": row["langs"]}),
                "career_months": (PASSED[row["months_status"]],
                                  {k: row[k] for k in ("relevant_months", "total_months", "unjudged_careers",
                                                       "unjudged_months", "months_status", "career_band",
                                                       "min_relevant_months", "max_relevant_months")}),
            }
            for rule, (ok, detail) in filters.items():
                cur.execute("""INSERT INTO screening_filters (application_id, rule, passed, detail, note)
                               VALUES (%s,%s,%s,%s,%s)
                               ON CONFLICT (application_id, rule) DO UPDATE
                               SET passed=EXCLUDED.passed, detail=EXCLUDED.detail, note=EXCLUDED.note, checked_at=now()""",
                            (row["application_id"], rule, ok, json.dumps(detail, ensure_ascii=False), note[rule]))
            row["notes"] = note
            out.append(row)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url")
    a = ap.parse_args(argv)
    with connect(a.db_url) as conn:
        rows = run(conn)
    for r in rows:
        shown = [n for n in r["notes"].values() if n]
        print(f"{r['candidate_code']} → {r['posting_code']}: {' / '.join(shown) if shown else '통과'} "
              f"| 언어 공고 {r['required_langs']} 지원자 {r['langs'] or '없음'} "
              f"| 관련 경력 {r['relevant_months']}개월 / 전체 {r['total_months']}개월 | 구간 {r['career_band'] or '미정'}")


if __name__ == "__main__":
    main()
