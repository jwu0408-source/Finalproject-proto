"""S2 입력: 이력서·handoff·코딩 결과·루브릭·직무를 DB에서 읽어 이식한 면접 노드가 쓰는 모양(dict)으로 만든다.

- 이력서는 가린 글만 만든다(이름·학교·회사·연락처, s0/lab/masking). 외부 API로 가는 질문 생성·평가 프롬프트에 들어가므로 원문을 그대로 두지 않는다.
- handoff 표(DB 0032)가 없으면 None → 1번은 이력서 원문, 2번은 인재상 기본 질문 + '결핍 가치 없음' 기록(FR-71·72).
- 코딩 결과가 없으면 None → 시작 난이도는 기본값(`interview.start_band_default`), 3번 질의는 이력서.
- 기술 평가 루브릭은 DB rubrics(stage='interview')에 둔다 — `load_rubric`이 데이터 행으로 적재(스키마 변경 없음).
"""
from __future__ import annotations

import json
from pathlib import Path

import psycopg

from interview_app.s0.lab import masking

RUBRIC_ID = "INTERVIEW-TECH"
RUBRIC_FILE = Path(__file__).resolve().parent / "data" / "answer_rubric.json"
BASIS_TEXT = {"no_citation": "이력서에서 행동 지표를 보여 주는 문장을 인용하지 못함",
              "lowest_coverage": "후보 가치 모두 인용이 있음 → 커버리지가 가장 낮은 가치를 열어서 질문"}
LEVEL_MAP = {"경력": "시니어"}


def load_rubric(conn: psycopg.Connection) -> list[dict]:
    """기술 평가 루브릭을 DB에 데이터 행으로 적재(이미 있으면 그대로)하고 항목 목록을 돌려준다. 배점 합이 100이 아니면 멈춘다."""
    row = conn.execute("SELECT body FROM rubrics WHERE rubric_id=%s ORDER BY version DESC LIMIT 1", (RUBRIC_ID,)).fetchone()
    if row is None:
        items = json.loads(RUBRIC_FILE.read_text(encoding="utf-8"))["tech"]
        if sum(i["max"] for i in items) != 100:
            raise ValueError("기술 평가 루브릭 배점 합이 100이 아닙니다")
        conn.execute("INSERT INTO rubrics (rubric_id, version, stage, body) VALUES (%s,1,'interview',%s) ON CONFLICT DO NOTHING",
                     (RUBRIC_ID, json.dumps({"tech": items}, ensure_ascii=False)))
        return items
    return row[0]["tech"]


def jobs(conn: psycopg.Connection) -> dict[str, dict]:
    return {code: {"name": name, "dept": code} for code, name in conn.execute("SELECT code, name FROM job_families")}


def candidate_from_db(conn: psycopg.Connection, application_id: int) -> dict | None:
    """실험실 가상 지원자(cand) 모양: job_role·applied_level·experiences(프로젝트·경력)·career_summary·collaboration. 모두 가린 글."""
    with conn.cursor() as cur:
        cur.execute("""SELECT p.job_family, p.career_level, h.career_band, r.resume_id, r.headline
                       FROM applications a JOIN job_postings p USING (posting_code) JOIN resumes r USING (application_id)
                       LEFT JOIN v_hard_filter h USING (application_id) WHERE a.application_id=%s""", (application_id,))
        row = cur.fetchone()
        if not row:
            return None
        family, plevel, band, rid, headline = row
        terms = masking.terms_for(cur, application_id)
        m = lambda x: masking.apply(x, terms)[0] if x else ""           # noqa: E731
        exps = []
        cur.execute("""SELECT ord, title, start_date, end_date, role, motivation, process_result, reflection FROM resume_projects
                       WHERE resume_id=%s ORDER BY ord""", (rid,))
        for ord_, title, sd, ed, role, mot, proc, refl in cur.fetchall():
            body = " ".join(x for x in (m(mot), m(proc), m(refl)) if x)
            exps.append({"exp_id": f"project#{ord_}", "title": m(title), "exp_type": "프로젝트", "role": m(role)[:60],
                         "start_date": str(sd), "end_date": str(ed) if ed else None, "description": body, "metrics": None})
        cur.execute("SELECT ord, role, start_ym, end_ym, duty_detail, summary_line FROM resume_careers WHERE resume_id=%s ORDER BY ord", (rid,))
        summaries = []
        for ord_, role, sd, ed, duty, line in cur.fetchall():
            if duty:
                exps.append({"exp_id": f"career#{ord_}", "title": m(role) or "경력", "exp_type": "경력", "role": m(role),
                             "start_date": str(sd), "end_date": str(ed) if ed else None, "description": m(duty), "metrics": None})
            if line:
                summaries.append(m(line))
        cur.execute("SELECT body FROM resume_essays WHERE resume_id=%s AND item='기술수행경험'", (rid,))
        essay = cur.fetchone()
    return {"candidate_id": str(application_id), "job_role": family, "applied_level": LEVEL_MAP.get(band or plevel, band or plevel),
            "experiences": exps, "career_summary": " / ".join(summaries) or m(headline), "collaboration": m(essay[0]) if essay else ""}


def handoff_from_db(conn: psycopg.Connection, application_id: int) -> dict | None:
    row = conn.execute("SELECT weak_value, weak_basis, check_in_list FROM handoff WHERE application_id=%s", (application_id,)).fetchone()
    if row is None:
        return None
    weak, basis, checks = row
    return {"deficit_value": weak, "deficit_reason": BASIS_TEXT.get(basis, ""),
            "check_in_list": [c["text"] if c.get("kind") == "check_in" else f"{c.get('text', '')} (1차 '부족' 요건)" for c in checks or []]}


def coding_from_db(conn: psycopg.Connection, application_id: int) -> dict | None:
    """coding_result의 interview_band와 weakness_summary(1·2·3번 합본)를 3번 질의용 글로. 둘 다 없으면 None."""
    row = conn.execute("""SELECT r.interview_band, r.weakness_summary FROM coding_result r JOIN coding_session s USING (session_id)
                          WHERE s.application_id=%s""", (application_id,)).fetchone()
    if row is None:
        return None
    band, ws = row
    parts = []
    if ws:
        for key, label in (("weakness_tags", "약점"), ("algorithms", "사용한 알고리즘"), ("strengths", "잘한 점")):
            if ws.get(key):
                parts.append(f"{label}: {', '.join(ws[key])}")
        if ws.get("failed_groups"):
            parts.append(f"실패한 그룹: {ws['failed_groups']}")
    return {"interview_band": band, "weakness_summary": " / ".join(parts)}
