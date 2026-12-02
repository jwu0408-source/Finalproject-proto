"""지원자가 서술 칸에 직접 쓴 이름·학교·회사명·연락처 가리기 (11-07 계정주: 실제 데이터 전 필수).

1차는 외부 API로 가므로, 외부로 나가는 글(항목 요약 요청, 평가 프롬프트의 이력서)은 모두 여기를 거친다.
RDB의 원문은 그대로 둔다(사내 보관, 원문 인용 검증에 필요). 원래는 PC의 추출 단계(extract.py)에서도
같은 규칙을 적용하는 것이 목표이고, 이 모듈은 적재·평가 단계의 두 번째 방어선이다.
"""
from __future__ import annotations

import re

SCHOOL_SUFFIX = re.compile(r"(대학교|대학원|대학|고등학교|중학교)$")


def terms_for(cur, app_id: int) -> list[tuple[str, str]]:
    """(가릴 낱말, 바꿀 표시) 목록. 긴 낱말부터 바꾸도록 정렬한다."""
    cur.execute("""SELECT p.name, p.phone, p.email, p.address, p.github_url, p.birth_date
                   FROM applications a JOIN candidate_pii p USING (candidate_id) WHERE a.application_id=%s""", (app_id,))
    row = cur.fetchone() or [None] * 6
    name, *contact = row
    out: list[tuple[str, str]] = []
    if name:
        out.append((name, "[이름]"))
        if len(name) == 3:                        # 한국 이름: 성을 뺀 이름만 쓴 경우 ("서진이는")
            out.append((name[1:], "[이름]"))
    out += [(str(c), "[연락처]") for c in contact if c]
    cur.execute("""SELECT e.school FROM resume_educations e JOIN resumes r USING (resume_id)
                   WHERE r.application_id=%s ORDER BY e.ord""", (app_id,))
    for (school,) in cur.fetchall():
        if not school:
            continue
        out.append((school, "[학교]"))
        stem = SCHOOL_SUFFIX.sub("", school)
        if len(stem) >= 2 and stem != school:
            out.append((stem + "대", "[학교]"))     # 가온대학교 → 가온대
    cur.execute("""SELECT c.company FROM resume_careers c JOIN resumes r USING (resume_id)
                   WHERE r.application_id=%s ORDER BY c.ord""", (app_id,))
    seen = {}
    for (comp,) in cur.fetchall():
        if comp and comp not in seen:
            seen[comp] = f"[회사{len(seen) + 1}]"
    out += list(seen.items())
    uniq = {t: tok for t, tok in out if len(t) >= 2}
    return sorted(uniq.items(), key=lambda kv: -len(kv[0]))


def apply(text: str | None, terms: list[tuple[str, str]]) -> tuple[str, int]:
    s, n = text or "", 0
    for t, tok in terms:
        if t in s:
            n += s.count(t)
            s = s.replace(t, tok)
    return s, n


def company_token(terms: list[tuple[str, str]], company: str | None) -> str:
    return dict(terms).get(company or "", "[회사]")


def banned_words(terms: list[tuple[str, str]]) -> list[str]:
    """외부 전송 직전에 남아 있으면 안 되는 낱말 (1차 PII_IN_TEXT와 같은 기준). 두 글자 이름은 가리되 검사에선 뺀다(오탐)."""
    return [t for t, _ in terms if len(t) >= 3 or not t.isalpha()]


def resume_tech_for_judge(cur, app_id: int) -> dict:
    """S3 judge 입력: 이력서 보유기술·기술수행경험 원문을 가린 글 (11-11 계정주 D13, DB 0027 근거 행).

    rows  = 근거 행마다 {"src", "ref_id", "text"}. final_report_ref와 같은 값:
            src 'resume_skill' → ref_id = resume_skills.resume_skill_id (보유기술 표 한 줄),
            src 'resume_essay' → ref_id = '기술수행경험' (resume_essays.item).
            text = 그 행의 가린 글. V9 quote 대조는 이 글에 대고 한다(RDB 원문 아님).
    text  = judge 프롬프트에 넣을 글. 행마다 [src:ref_id] 머리를 붙인다.
    banned = 외부 전송 직전 검사 낱말. 프롬프트 전체에 대고 다시 검사할 것.
    100자 규칙(11-06 결정 3)과 무관하다: 요약 단위(resume_text_units)가 아니라 원본 행을 읽는다.
    """
    terms = terms_for(cur, app_id)

    def m(x):
        return apply(x, terms)[0]

    rows = []
    cur.execute("""SELECT s.resume_skill_id, s.field_raw, s.skill_text_raw, s.description, s.is_empty
                   FROM resume_skills s JOIN resumes r USING (resume_id)
                   WHERE r.application_id=%s ORDER BY s.ord""", (app_id,))
    for sid, field, what, desc, empty in cur.fetchall():
        line = f"{m(field)}: {'기재사항 없음' if empty else m(what)}" + (f" — {m(desc)}" if desc else "")
        rows.append({"src": "resume_skill", "ref_id": sid, "text": line})
    cur.execute("""SELECT e.body FROM resume_essays e JOIN resumes r USING (resume_id)
                   WHERE r.application_id=%s AND e.item='기술수행경험'""", (app_id,))
    essay = cur.fetchone()
    if essay and essay[0]:
        rows.append({"src": "resume_essay", "ref_id": "기술수행경험", "text": m(essay[0])})
    text = "\n".join(f"[{r['src']}:{r['ref_id']}] {r['text']}" for r in rows)
    return {"rows": rows, "text": text, "banned": banned_words(terms)}
