"""정제 JSON → DB 적재. DB 세션 사본(0031 상태 목록)에 이력서 세션의 가림·원문 대체 처리(insert_units)를 합친 복사본.
원본(ProjectNewLab·db_lab zip)은 그대로 두고 이 파일만 고친다. CLI는 뺐다(그래프 노드가 호출).

  python -m load.load_resumes fixtures/*.json                       # 항목만 (요약·임베딩 없음)
  python -m load.load_resumes fixtures/*.json --summarizer ollama --embed bge-m3
  python -m load.load_resumes --post-pass T01 --summarizer ollama --embed bge-m3   # 1차 합격자만
  --replace : 같은 지원자·공고 지원을 지우고 다시 적재

한 파일 = 한 트랜잭션. 실패하면 그 지원자는 아무것도 남지 않는다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from interview_app.s0.lab import masking
from interview_app.s0.lab.common import (FALLBACK_VER, MIN_UNIT_CHARS, SUMMARY_PROMPT_VER,
                                          summarize_checked, vec_literal)

FIELD_LABEL = {"career_duty": "경력직무 상세", "project": "프로젝트", "skills": "보유기술", "motivation": "지원동기",
               "tech_experience": "기술수행경험 및 문제해결경험", "aspiration": "입사후포부",
               "personality": "성격의 장/단점"}
ESSAY_FIELD = {"지원동기": "motivation", "기술수행경험": "tech_experience",
               "입사후포부": "aspiration", "성격장단점": "personality"}


def project_text(p: dict) -> str:
    parts = [("동기/목표", p.get("motivation")), ("개발환경", p.get("env_raw")),
             ("담당역할", p.get("role")), ("작업과정 및 성과", p.get("process_result")),
             ("느낀점", p.get("reflection"))]
    return "\n".join(f"{k}: {v}" for k, v in parts if v)


def skills_text(skills: list[dict]) -> str:
    """보유기술 표 전체를 한 단위로 (0004). '기재사항 없음' 행도 설명의 부정문을 그대로 둔다."""
    lines = []
    for s in skills:
        what = "기재사항 없음" if s["is_empty"] else s["skill_text_raw"]
        desc = f" — {s['description']}" if s.get("description") else ""
        lines.append(f"{s['field_raw']}: {what}{desc}")
    return "\n".join(lines)


def split_tokens(text: str) -> list[str]:
    return [t.strip() for t in re.split(r"[,/]", text) if t.strip()]


def units_for(d: dict, phase: str) -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    if phase == "screening":
        for i, c in enumerate(d["careers"], 1):
            if c.get("duty_detail"):
                out.append(("career_duty", i, c["duty_detail"]))
        for i, p in enumerate(d["projects"], 1):
            out.append(("project", i, project_text(p)))
        if d.get("skills"):
            out.append(("skills", 1, skills_text(d["skills"])))
    for item, field in ESSAY_FIELD.items():
        is_post = field in ("aspiration", "personality")
        if (phase == "post_pass") == is_post and d["essays"].get(item):
            out.append((field, 1, d["essays"][item]))
    return out


def _banned_words(cur, app_id: int) -> list[str]:
    """가린 뒤에도 남아 있으면 외부로 보내지 않을 낱말 (마스킹 누락 대비, 두 번째 검사)."""
    return [t for t, _ in masking.terms_for(cur, app_id) if len(t) >= 3 or not t.isalpha()]


def insert_units(cur, app_id: int, d: dict, phase: str, summarizer, embedder, report: dict) -> None:
    rows = []
    terms = masking.terms_for(cur, app_id)
    banned = _banned_words(cur, app_id) if summarizer and getattr(summarizer, "external", False) else []
    if hasattr(summarizer, "banned"):                    # 우리 쪽 추가: 라우터가 보내기 직전 낱말을 다시 검사
        summarizer.banned = banned
    for field, ord_, text in units_for(d, phase):
        if len(text) < MIN_UNIT_CHARS:
            report["below_100"].append(f"{field}#{ord_} ({len(text)}자, RDB에만)")
            continue
        summary, why = (None, "")
        sent, n_masked = masking.apply(text, terms)              # 11-07: 외부로 나가는 글은 가린 글
        if n_masked:
            report["masked"].append(f"{field}#{ord_} {n_masked}곳")
        leaked = [b for b in banned if b in sent]
        if summarizer and getattr(summarizer, "external", False) and leaked:
            report["summary_rejected"].append(f"{field}#{ord_}: PII_IN_TEXT {len(leaked)}건 — 외부로 보내지 않음")
        elif summarizer:
            summary, why = summarize_checked(summarizer, FIELD_LABEL[field], sent)
            if summary is None:
                report["summary_rejected"].append(f"{field}#{ord_}: {why}")
        fallback = bool(summarizer) and summary is None          # 계정주 선택 ②: 검색에서 빠지지 않게 원문을 임베딩
        if fallback:
            summary = text                                        # 0001 CHECK(embedding → summary NOT NULL) 때문에
            report["summary_fallback"].append(f"{field}#{ord_}")  # summary 칸에 원문, summary_prompt_ver = original_fallback
        rows.append([field, ord_, text, summary, fallback])
    vecs = embedder([r[3] for r in rows if r[3]]) if (embedder and any(r[3] for r in rows)) else []
    vi = iter(vecs)
    for field, ord_, text, summary, fallback in rows:
        emb = vec_literal(next(vi)) if (embedder and summary) else None
        cur.execute(
            """INSERT INTO resume_text_units
               (application_id, source_field, source_ord, phase, original, summary, summary_model,
                summary_prompt_ver, embedding, embed_model)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::vector,%s)""",
            (app_id, field, ord_, phase, text, summary,
             ("none:original" if fallback else summarizer.model) if summary else None,
             (FALLBACK_VER if fallback else SUMMARY_PROMPT_VER) if summary else None,
             emb, embedder.name if emb else None))
        report["units"].append(f"{field}#{ord_}" + (" +원문대체" if fallback else " +요약" if summary else "")
                               + (" +벡터" if emb else ""))


def load_one(conn, d: dict, replace: bool, summarizer, embedder) -> dict:
    report = {"code": d["candidate_code"], "unmapped_fields": [], "unmatched_tokens": [],
              "below_100": [], "summary_rejected": [], "summary_fallback": [], "masked": [], "units": []}
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT candidate_id FROM candidates WHERE candidate_code=%s", (d["candidate_code"],))
        row = cur.fetchone()
        if row:
            cid = row[0]
            cur.execute("SELECT application_id FROM applications WHERE candidate_id=%s AND posting_code=%s",
                        (cid, d["posting_code"]))
            if cur.fetchone():
                if not replace:
                    raise SystemExit(f"{d['candidate_code']} → {d['posting_code']} 이미 적재됨 (--replace)")
                cur.execute("DELETE FROM applications WHERE candidate_id=%s AND posting_code=%s",
                            (cid, d["posting_code"]))
        else:
            cur.execute("INSERT INTO candidates (candidate_code) VALUES (%s) RETURNING candidate_id",
                        (d["candidate_code"],))
            cid = cur.fetchone()[0]
        pii = d["pii"]
        cur.execute("""INSERT INTO candidate_pii (candidate_id,name,gender,birth_date,phone,email,address,github_url)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (candidate_id) DO UPDATE SET name=EXCLUDED.name, gender=EXCLUDED.gender,
                         birth_date=EXCLUDED.birth_date, phone=EXCLUDED.phone, email=EXCLUDED.email,
                         address=EXCLUDED.address, github_url=EXCLUDED.github_url""",
                    (cid, pii["name"], pii.get("gender"), pii.get("birth_date"), pii.get("phone"),
                     pii.get("email"), pii.get("address"), pii.get("github_url")))
        cur.execute("""INSERT INTO applications (candidate_id, posting_code, as_of) VALUES (%s,%s,%s)
                       RETURNING application_id""", (cid, d["posting_code"], d["as_of"]))
        app_id = cur.fetchone()[0]
        stored = {k: v for k, v in d.items() if k != "pii"}          # 개인정보는 extracted에 넣지 않음
        cur.execute("""INSERT INTO resumes (application_id, form_version, file_name, file_sha256, headline, extracted)
                       VALUES (%s,%s,%s,%s,%s,%s) RETURNING resume_id""",
                    (app_id, d["form_version"], d.get("file_name"), d.get("file_sha256"), d.get("headline"),
                     json.dumps(stored, ensure_ascii=False)))
        rid = cur.fetchone()[0]

        for i, e in enumerate(d["educations"], 1):
            cur.execute("""INSERT INTO resume_educations VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (rid, i, e["start_ym"], e["end_ym"], e["school"], e.get("major"), e.get("gpa"),
                         e.get("gpa_scale"), e.get("status")))
        for i, a in enumerate(d["awards"], 1):
            cur.execute("INSERT INTO resume_awards VALUES (%s,%s,%s,%s,%s,%s)",
                        (rid, i, a["award_ym"], a["name"], a.get("issuer"), a.get("description")))
        for i, c in enumerate(d["careers"], 1):
            cur.execute("""INSERT INTO resume_careers VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (rid, i, c["company"], c.get("role"), c["start_ym"], c.get("end_ym"), c["months"],
                         c.get("summary_line"), c.get("duty_detail"), c.get("is_relevant")))
        for i, c in enumerate(d["certs"], 1):
            cur.execute("INSERT INTO resume_certs VALUES (%s,%s,%s,%s,%s)",
                        (rid, i, c["acquired_ym"], c["name"], c.get("issuer")))
        for i, t in enumerate(d["trainings"], 1):
            cur.execute("INSERT INTO resume_trainings VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (rid, i, t["start_ym"], t["end_ym"], t.get("institution"), t["course"], t.get("detail")))
        cur.execute("SELECT field_raw FROM skill_field_map")
        mapped = {r[0] for r in cur.fetchall()}
        for i, s in enumerate(d["skills"], 1):
            cur.execute("""INSERT INTO resume_skills (resume_id, ord, field_raw, skill_text_raw, description, is_empty)
                           VALUES (%s,%s,%s,%s,%s,%s) RETURNING resume_skill_id""",
                        (rid, i, s["field_raw"], s["skill_text_raw"], s.get("description"), s["is_empty"]))
            sid = cur.fetchone()[0]
            if s["field_raw"] not in mapped:
                report["unmapped_fields"].append(s["field_raw"])
            if s["is_empty"]:
                continue
            for tok in dict.fromkeys(split_tokens(s["skill_text_raw"])):
                cur.execute("SELECT skill_id FROM skill_aliases WHERE alias=lower(%s)", (tok,))
                hit = cur.fetchone()
                cur.execute("INSERT INTO resume_skill_items VALUES (%s,%s,%s)", (sid, tok, hit[0] if hit else None))
                if not hit:
                    report["unmatched_tokens"].append(tok)
        for i, p in enumerate(d["projects"], 1):
            cur.execute("""INSERT INTO resume_projects VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (rid, i, p["title"], p.get("url"), p.get("start_date"), p.get("end_date"),
                         p.get("team_size"), p.get("motivation"), p.get("env_raw"), p.get("role"),
                         p.get("process_result"), p.get("reflection")))
        for item, body in d["essays"].items():
            cur.execute("INSERT INTO resume_essays VALUES (%s,%s,%s)", (rid, item, body))

        insert_units(cur, app_id, d, "screening", summarizer, embedder, report)
    return report


def load_post_pass(conn, code: str, summarizer, embedder) -> list[dict]:
    reports = []
    with conn.cursor() as cur:
        cur.execute("""SELECT a.application_id, r.extracted FROM applications a
                       JOIN candidates c USING (candidate_id) JOIN resumes r USING (application_id)
                       WHERE c.candidate_code=%s
                         AND a.status IN ('screen_passed','coding_waiting','scheduled','invite_sent','coding','interview','report_ready','final_pass','final_fail')  -- no_show는 화상이 없어 뺌 (1111b)""", (code,))   # 0017·0025·0026
        apps = cur.fetchall()
    if not apps:   # 한 사람이 여러 공고에 지원할 수 있으므로 합격한 지원 건만 (DB 트리거가 한 번 더 막음)
        raise SystemExit(f"{code}: 1차 합격한 지원 건 없음")
    for app_id, extracted in apps:
        report = {"code": code, "below_100": [], "summary_rejected": [], "summary_fallback": [], "masked": [], "units": []}
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM resume_text_units WHERE application_id=%s AND phase='post_pass'", (app_id,))
            insert_units(cur, app_id, extracted, "post_pass", summarizer, embedder, report)
        reports.append(report)
    return reports
