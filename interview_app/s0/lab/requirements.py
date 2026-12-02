"""1차 요건 목록 = 공고의 부서 인력 요청서(HRQ) 요건 항목 (11-08 계정주 D23·D27, DB 0014 v_posting_requirements).

[대체됨] 11-07 D15: 공고 직군의 JD 요구역량 체크리스트(JDC-…). 0014부터 JD는 ① 기술 강점 요약(strength_vs_jdcheck)으로만 쓴다.
[대체됨] 11-06: HRQ s2 문장을 규칙으로 나누던 방식 (HRQ-…-Rn). 이제 문서가 요건을 항목으로 나눠 쓴다 (R9).

뷰가 정한 것을 그대로 쓴다 (LLM으로 요건을 만들지 않음):
  신입·주니어 공고 = '구분: 필수' 항목,  시니어 공고 = 필수 + 우대, 공고 구간이 항목의 레벨에 있어야 함 (0008 규칙)
요건 ID = 뷰의 requirement_id (헤딩 첫 낱말, 예 HRQ-BE-TKT-R1). sec(s5…)는 ID가 아니다 (0014 보고 3-3).
요건 문장 = 항목 이름 + '요건:' 줄.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

KIND_KO = {"required": "필수", "preferred": "우대"}
GUIDANCE = [
    "필수 항목은 공고 레벨에서 확인할 요건이다. 우대 항목(시니어 공고에만 있음)은 점수가 아니며, 없어도 감점 표현을 쓰지 않는다.",
    "요건의 낱말이 이력서와 겹친다고 충족이 아니다. 그 일을 실제로 한 서술이 있어야 한다.",
    "'요건 → 이력서 가까운 항목'은 검색 결과다. 어느 칸을 먼저 읽을지 알려 줄 뿐이며, 라벨은 이력서 원문으로 정한다.",
]


@dataclass
class Requirement:
    req_id: str
    kind: str                      # required | preferred (DB screening_labels.kind)
    text: str
    chunk_id: str


def line(text: str, label: str) -> str:
    m = re.search(rf"{label}:\s*([^\n]+)", text)
    return m.group(1).strip() if m else ""


def requirement_text(heading: str, req_id: str, chunk_text: str) -> str:
    name = heading.replace(req_id, "", 1).strip()
    body = line(chunk_text, "요건")
    return " / ".join(x for x in (name, body) if x)


def load(cur, posting_code: str) -> tuple[list[Requirement], list[str]]:
    cur.execute("""SELECT v.requirement_id, v.kind, v.heading, v.chunk_id, c.chunk_text
                   FROM v_posting_requirements v JOIN v_search_chunks c USING (chunk_id)
                   WHERE v.posting_code = %s ORDER BY v.chunk_id""", (posting_code,))
    rows = cur.fetchall()
    if not rows:
        raise LookupError(f"{posting_code}: HRQ 요건 항목이 없습니다 (공고 hrq_doc·17 부서 인력 요청서 적재 확인)")
    rows.sort(key=lambda r: (r[0].rsplit("-R", 1)[0], int(r[0].rsplit("-R", 1)[1])))   # R1, R2, … R10 순서
    reqs = [Requirement(rid, kind, requirement_text(head, rid, text), cid) for rid, kind, head, cid, text in rows]
    return reqs, GUIDANCE
