"""입사지원서 v0.3 PDF → 적재용 정제 JSON (테스트 fixture 생성용).

운영 경로는 PC의 resume/extract.py 입니다. 이 도구는 DB 적재를 검증하려고 만든 것이며,
출력 키는 README.md의 「정제 JSON 계약」을 따릅니다. extract.py 출력과 다르면 한쪽으로 합일해야 합니다.

사용:
  python tools/pdf_to_fixture.py 이력서.pdf --code B07 --posting JP-BE-02 --as-of 2026-11-06 \
      --relevant 0 -o fixtures/B07.json
  --relevant: 경력 칸 순서대로 관련 경력 여부 (1/0). 생략하면 null(미판정).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import pdfplumber
from kiwipiepy import Kiwi

_kiwi = Kiwi()
YM = r"(\d{4})\.(\d{2})"


def join_lines(cell: str | None) -> str:
    """셀 안 줄바꿈을 잇는다. 경계에서만 Kiwi로 띄어쓰기 여부를 판정."""
    if not cell:
        return ""
    lines = [l.strip() for l in cell.split("\n") if l.strip()]
    out = lines[0] if lines else ""
    for nxt in lines[1:]:
        a = out.split(" ")[-1]
        b = nxt.split(" ")[0]
        if a.endswith((".", ",", ")", ":")) or re.search(r"[A-Za-z0-9]$", a):
            glue = " "
        else:
            spaced = _kiwi.space(a + b, reset_whitespace=True)
            # spaced에서 a의 글자 수만큼 지난 자리 바로 뒤가 공백이면 띄움
            seen, glue = 0, ""
            for i, ch in enumerate(spaced):
                if ch != " ":
                    seen += 1
                if seen == len(a):
                    glue = " " if spaced[i + 1:i + 2] == " " else ""
                    break
        out = out + glue + nxt
    return out


def ym(s: str) -> str | None:
    m = re.search(YM, s or "")
    return f"{m.group(1)}-{m.group(2)}-01" if m else None


def period(s: str) -> tuple[str | None, str | None]:
    ms = re.findall(YM, s or "")
    start = f"{ms[0][0]}-{ms[0][1]}-01" if ms else None
    end = f"{ms[1][0]}-{ms[1][1]}-01" if len(ms) > 1 else None
    return start, end


def months_between(start: str, end: str) -> int:
    y1, m1 = int(start[:4]), int(start[5:7])
    y2, m2 = int(end[:4]), int(end[5:7])
    return (y2 - y1) * 12 + (m2 - m1) + 1     # 양 끝 달 포함


def none_if_empty(v: str) -> str | None:
    return None if (not v or v in ("기재사항 없음", "등록 계정 없음")) else v


def parse(pdf_path: Path) -> dict:
    tables: list[list[list[str]]] = []
    raw_tables: list = []      # 의도된 줄바꿈(교육과정 제목/내용)을 보려고 원본도 보관
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for t in page.extract_tables():
                tables.append([[join_lines(c) for c in row] for row in t])
                raw_tables.append(t)

    r: dict = {"form_version": "v0.3", "file_name": pdf_path.name,
               "file_sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
               "headline": None, "pii": {}, "educations": [], "awards": [], "careers": [],
               "certs": [], "trainings": [], "career_details": [], "skills": [], "projects": [],
               "essays": {}}
    warnings: list[str] = []
    essay_keys = {"지원동기": "지원동기", "기술수행경험 및 문제해결경험": "기술수행경험",
                  "입사후포부": "입사후포부", "성격의 장/단점": "성격장단점"}

    for t, raw in zip(tables, raw_tables):
        first = t[0][0]
        if first.startswith("사진") or (len(t[0]) == 2 and t[0][1].startswith("사진")):
            r["headline"] = t[0][0]
        elif first == "성명":
            kv = {row[0].replace(" ", ""): row[1] for row in t}
            name, _, gender = kv.get("성명", "").partition(" / ")
            bd = re.search(r"(\d{4})년 (\d{2})월 (\d{2})일", kv.get("생년월일", ""))
            phone, _, email = kv.get("휴대전화/E-mail", "").partition(" / ")
            gh = none_if_empty(kv.get("Github", ""))
            r["pii"] = {"name": name, "gender": gender or None,
                        "birth_date": "-".join(bd.groups()) if bd else None,
                        "phone": phone or None, "email": email or None,
                        "address": kv.get("주소"), "github_url": gh.split(" ")[0] if gh else None}
        elif first == "수상일":
            for row in t[1:]:
                r["awards"].append({"award_ym": ym(row[0]), "name": row[1], "issuer": row[2], "description": row[3]})
        elif first == "취득일":
            for row in t[1:]:
                r["certs"].append({"acquired_ym": ym(row[0]), "name": row[1], "issuer": row[2]})
        elif first.startswith("교육기간"):
            kv = {row[0]: row[1] for row in t}
            s, e = period(kv.get("교육기간 / 기관", ""))
            raw_course = next((row[1] for row in raw if (row[0] or "") == "교육과정"), "") or ""
            first_line, _, rest = raw_course.partition("\n")   # 첫 줄 = 과정명, 나머지 = 내용
            r["trainings"].append({"start_ym": s, "end_ym": e,
                                   "institution": kv.get("교육기간 / 기관", "").split(" / ")[-1],
                                   "course": first_line.strip(), "detail": join_lines(rest) or None})
        elif first.startswith("회사명"):
            kv = {row[0]: row[1] for row in t}
            r["career_details"].append({"company": kv[first].split(" / ")[0], "duty_detail": kv.get("수행 직무")})
        elif first == "분야":
            for row in t[1:]:
                field = row[0].replace(" ", "") if row[0].replace(" ", "") in ("프론트엔드개발", "백엔드개발") else row[0]
                field = {"프론트엔드개발": "프론트엔드 개발", "백엔드개발": "백엔드 개발"}.get(field, field)
                r["skills"].append({"field_raw": field, "skill_text_raw": row[1], "description": row[2],
                                    "is_empty": row[1] == "기재사항 없음"})
        elif first.startswith("프로젝트주제"):
            kv = {row[0].split(" /")[0].replace(" ", ""): row[1] for row in t}
            title = kv.get("프로젝트주제", "")
            period_txt = next((row[1] for row in t if row[0].startswith("수행기간")), "")
            ds = re.findall(r"(\d{4})\.(\d{2})\.(\d{2})", period_txt)
            team = re.search(r"/ (\d+)명", period_txt)
            env_key = next((row[0] for row in t if row[0].startswith("개발환경")), None)
            url = kv.get("프로젝트주소", "")
            r["projects"].append({
                "title": title.split(" / ")[-1], "topic": title.split(" / ")[0],
                "url": url.split(" ")[0] if url.startswith("http") else None,
                "start_date": "-".join(ds[0]) if ds else None, "end_date": "-".join(ds[1]) if len(ds) > 1 else None,
                "team_size": int(team.group(1)) if team else None,
                "motivation": next((row[1] for row in t if row[0].startswith("동기")), None),
                "env_raw": next((row[1] for row in t if row[0] == env_key), None),
                "role": kv.get("담당역할"),
                "process_result": kv.get("작업과정및성과"),
                "reflection": next((row[1] for row in t if row[0].startswith("느낀점")), None)})
        elif first in essay_keys:
            r["essays"][essay_keys[first]] = t[0][1]
        elif re.match(YM + r" - " + YM, first) and len(t[0]) == 3:      # 학력
            for row in t:
                s, e = period(row[0])
                parts = row[1].split(" / ")
                gpa = re.match(r"([\d.]+)·([\d.]+)", parts[2]) if len(parts) > 2 else None
                r["educations"].append({"start_ym": s, "end_ym": e, "school": parts[0],
                                        "major": parts[1] if len(parts) > 1 else None,
                                        "gpa": float(gpa.group(1)) if gpa else None,
                                        "gpa_scale": float(gpa.group(2)) if gpa else None, "status": row[2]})
        elif re.match(YM, first) and len(t[0]) == 2:                      # 경력사항
            for row in t:
                s, e = period(row[0])
                mm = re.match(r"^(.*?) / (.*?) / 총 ((?:\d+년)?\s?(?:\d+개월)?)\s*(.*)$", row[1])
                if not mm:
                    warnings.append(f"경력 칸 형식 다름: {row[1][:40]}")
                    continue
                company, role, total, line = mm.groups()
                m = months_between(s, e) if s and e else None
                r["careers"].append({"company": company.strip(), "role": role.strip() or None,
                                     "start_ym": s, "end_ym": e, "months": m,
                                     "total_text": "총 " + total.strip(), "summary_line": line or None})
        else:
            warnings.append(f"분류 못한 표: {first[:30]}")

    # 경력직무 상세를 회사명으로 경력에 붙임
    details = {d["company"]: d["duty_detail"] for d in r.pop("career_details")}
    for c in r["careers"]:
        c["duty_detail"] = details.pop(c["company"], None)
        yrs = re.search(r"(\d+)년", c["total_text"]); mos = re.search(r"(\d+)개월", c["total_text"])
        stated = (int(yrs.group(1)) if yrs else 0) * 12 + (int(mos.group(1)) if mos else 0)
        if c["months"] is not None and stated and stated != c["months"]:
            warnings.append(f"{c['company']}: 기간 계산 {c['months']}개월 ≠ 적힌 값 {c['total_text']}")
    for leftover in details:
        warnings.append(f"경력사항에 없는 경력직무 상세: {leftover}")
    r["warnings"] = warnings
    return r


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--code", required=True)
    ap.add_argument("--posting", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--relevant", default="", help="경력 순서대로 1/0, 예: 1,0")
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args()
    r = parse(a.pdf)
    flags = [f.strip() for f in a.relevant.split(",") if f.strip()]
    for i, c in enumerate(r["careers"]):
        c["is_relevant"] = (flags[i] == "1") if i < len(flags) else None
    out = {"candidate_code": a.code, "posting_code": a.posting, "as_of": a.as_of, **r}
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for w in r["warnings"]:
        print("경고:", w, file=sys.stderr)
    print(f"{a.o}  경력 {len(r['careers'])} · 보유기술 {len(r['skills'])} · 프로젝트 {len(r['projects'])} · 자소서 {len(r['essays'])}")


if __name__ == "__main__":
    main()
