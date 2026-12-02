"""[정본은 이력서 세션 (11-07 계정주). 이 사본은 DB 테스트용 fixture 적재에만 쓴다. 이력서 JSON 형식(계약)은 DB 세션이 관리.]
정제 JSON → DB 적재 (DB TRD 11-06 v0.1).

  python -m load.load_resumes fixtures/*.json                       # 항목만 (요약·임베딩 없음)
  python -m load.load_resumes fixtures/*.json --summarizer ollama --embed bge-m3
  python -m load.load_resumes --post-pass T01 --summarizer ollama --embed bge-m3   # 1차 합격자만
  --replace : 같은 지원자·공고 지원을 지우고 다시 적재

한 파일 = 한 트랜잭션. 실패하면 그 지원자는 아무것도 남지 않는다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from load.common import (MIN_UNIT_CHARS, SUMMARY_PROMPT_VER, BgeM3Embedder, OllamaSummarizer,
                         connect, summarize_checked, vec_literal)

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


def insert_units(cur, app_id: int, d: dict, phase: str, summarizer, embedder, report: dict) -> None:
    rows = []
    for field, ord_, text in units_for(d, phase):
        if len(text) < MIN_UNIT_CHARS:
            report["below_100"].append(f"{field}#{ord_} ({len(text)}자, RDB에만)")
            continue
        summary, why = (None, "")
        if summarizer:
            summary, why = summarize_checked(summarizer, FIELD_LABEL[field], text)
            if summary is None:
                report["summary_rejected"].append(f"{field}#{ord_}: {why}")
        rows.append([field, ord_, text, summary])
    vecs = embedder([r[3] for r in rows if r[3]]) if (embedder and any(r[3] for r in rows)) else []
    vi = iter(vecs)
    for field, ord_, text, summary in rows:
        emb = vec_literal(next(vi)) if (embedder and summary) else None
        cur.execute(
            """INSERT INTO resume_text_units
               (application_id, source_field, source_ord, phase, original, summary, summary_model,
                summary_prompt_ver, embedding, embed_model)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::vector,%s)""",
            (app_id, field, ord_, phase, text, summary,
             summarizer.model if summary else None, SUMMARY_PROMPT_VER if summary else None,
             emb, embedder.name if emb else None))
        report["units"].append(f"{field}#{ord_}" + (" +요약" if summary else "") + (" +벡터" if emb else ""))


def load_one(conn, d: dict, replace: bool, summarizer, embedder) -> dict:
    report = {"code": d["candidate_code"], "unmapped_fields": [], "unmatched_tokens": [],
              "below_100": [], "summary_rejected": [], "units": []}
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
                         AND a.status IN ('screen_passed','coding_waiting','scheduled','invite_sent','coding','interview','report_ready','final_pass','final_fail','no_show')""", (code,))   # 0017·0025·0026
        apps = cur.fetchall()
    if not apps:   # 한 사람이 여러 공고에 지원할 수 있으므로 합격한 지원 건만 (DB 트리거가 한 번 더 막음)
        raise SystemExit(f"{code}: 1차 합격한 지원 건 없음")
    for app_id, extracted in apps:
        report = {"code": code, "below_100": [], "summary_rejected": [], "units": []}
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM resume_text_units WHERE application_id=%s AND phase='post_pass'", (app_id,))
            insert_units(cur, app_id, extracted, "post_pass", summarizer, embedder, report)
        reports.append(report)
    return reports


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--post-pass", metavar="CODE")
    ap.add_argument("--summarizer", choices=["none", "ollama"], default="none")
    ap.add_argument("--embed", choices=["none", "bge-m3"], default="none")
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--embed-device", default="cpu",
                    help="bge-m3 장치. 기본 cpu: 요약 중인 Ollama와 VRAM 6GB를 다투지 않게")
    ap.add_argument("--db-url")
    a = ap.parse_args(argv)
    # Windows cmd는 *.json을 펼치지 않으므로 직접 펼침
    files: list[Path] = []
    for f in a.files:
        files += sorted(Path().glob(str(f))) if any(ch in str(f) for ch in "*?") else [f]
    if a.embed != "none" and a.summarizer == "none":
        ap.error("임베딩은 요약을 대상으로 합니다 (11-06 결정 3). --summarizer ollama 를 함께 주세요.")
    summarizer = OllamaSummarizer() if a.summarizer == "ollama" else None
    embedder = BgeM3Embedder(a.embed_device) if a.embed == "bge-m3" else None
    with connect(a.db_url) as conn:
        if a.post_pass:
            reports = load_post_pass(conn, a.post_pass, summarizer, embedder)
        else:
            reports = [load_one(conn, json.loads(f.read_text(encoding="utf-8")), a.replace, summarizer, embedder)
                       for f in files]
    for r in reports:
        print(f"[{r['code']}] 벡터 단위: {', '.join(r['units']) or '없음'}")
        for key, label in [("below_100", "100자 미만"), ("summary_rejected", "요약 검증 실패"),
                           ("unmapped_fields", "미매핑 분야"), ("unmatched_tokens", "사전 밖 기술")]:
            if r.get(key):
                print(f"   {label}: {', '.join(dict.fromkeys(r[key]))}")


if __name__ == "__main__":
    sys.exit(main())
