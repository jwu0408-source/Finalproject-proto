"""문제 풀 ↔ DB 0020 (coding_problem · coding_wrong_code · coding_case).

DB 0020 coding_problem에는 제목·입출력 설명·제약·설명·예시 칸이 없고 `statement`(지문) 하나뿐이다. 스키마는 바꾸지 않고(OPEN-E5),
`statement`에 아래 머리 제목으로 합쳐 넣고 `parse_statement`로 되돌린다. 케이스(입력·기대 출력)는 coding_case(채점 표본 100개)가 기준이다.

  # <제목>
  <지문>
  ## 입력 / ## 출력 / ## 제약 / ## 설명 / ## 예시 (예시는 JSON 한 줄씩)
"""
from __future__ import annotations

import json
import re

import psycopg

from interview_app.s1.engine import db0020 as D20
from interview_app.s1.engine import problems as PR

SYSTEM_AUTO = "system:auto"                     # 검증 통과 자동 승인 (코딩 TRD 4장 '문제 생성과 승인')
HEADS = ("입력", "출력", "제약", "설명", "예시")


def compose_statement(P: dict) -> str:
    parts = [f"# {P.get('title') or P['id']}", "", (P.get("statement") or "").strip()]
    inp = P.get("input") or ("인자: " + ", ".join(P["params"]) if P.get("params") else "")
    for head, body in (("입력", inp), ("출력", P.get("output") or ""),
                       ("제약", "\n".join(f"- {c}" for c in P.get("constraints") or [])),
                       ("설명", P.get("explanation") or ""),
                       ("예시", "\n".join(json.dumps(s, ensure_ascii=False) for s in P.get("samples") or []))):
        if body and body.strip():
            parts += ["", f"## {head}", body.strip()]
    return "\n".join(parts)


def parse_statement(text: str) -> dict:
    """compose_statement의 역. 화면(6단계)이 쓴다."""
    m = re.match(r"# (.*)\n\n", text)
    title = m.group(1) if m else ""
    body = text[m.end():] if m else text
    pieces = re.split(r"\n\n## (" + "|".join(HEADS) + r")\n", body)
    out = {"title": title, "statement": pieces[0].strip()}
    for head, val in zip(pieces[1::2], pieces[2::2]):
        out[head] = val.strip()
    if "제약" in out:
        out["제약"] = [x[2:] for x in out["제약"].splitlines() if x.startswith("- ")]
    if "예시" in out:
        out["예시"] = [json.loads(x) for x in out["예시"].splitlines() if x.strip()]
    return out


def rows_for(P: dict, wrong_codes: dict | None = None) -> dict:
    """lab db0020 변환 + DB 칸에 없는 값은 statement로 합친다. 코드 없는 오답은 뺀다(coding_wrong_code.code NOT NULL)."""
    r = D20.problem_rows(P, wrong_codes)
    p = r["coding_problem"]
    p["statement"] = compose_statement({**P, "statement": P.get("statement")})
    for k in ("title", "input_desc", "output_desc", "constraints", "samples"):
        p.pop(k, None)
    r["coding_wrong_code"] = [w for w in r["coding_wrong_code"] if w["code"]]
    return r


def save_problem(conn: psycopg.Connection, rows: dict, *, approve: bool = True) -> None:
    """초안으로 넣고 오답·케이스를 채운 뒤 상태를 올린다(DB 트리거: 오답 2개 이상·채점 표본 100개는 올릴 때 검사).
    같은 판본이 이미 있으면 건드리지 않는다(시험에 쓰인 판본은 고치지 않음)."""
    p = rows["coding_problem"]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT 1 FROM coding_problem WHERE problem_id=%s AND version=%s", (p["problem_id"], p["version"]))
        if cur.fetchone():
            return
        want = p["status"]
        cur.execute("""INSERT INTO coding_problem (problem_id, version, slot, grade, type, mode, origin, status, statement,
                         answer_java, answer_python, brute_force, generator, checker, java_call, java_sig, time_limit_ms,
                         prompt_version, source_doc_ids)
                       VALUES (%(problem_id)s,%(version)s,%(slot)s,%(grade)s,%(type)s,%(mode)s,%(origin)s,'draft',%(statement)s,
                         %(answer_java)s,%(answer_python)s,%(brute_force)s,%(generator)s,%(checker)s,%(java_call)s,%(java_sig)s,
                         %(time_limit_ms)s,%(prompt_version)s,%(source_doc_ids)s)""",
                    {**p, "time_limit_ms": json.dumps(p["time_limit_ms"])})
        for w in rows["coding_wrong_code"]:
            cur.execute("""INSERT INTO coding_wrong_code (problem_id, version, wrong_id, kind, language, code)
                           VALUES (%(problem_id)s,%(version)s,%(wrong_id)s,%(kind)s,%(language)s,%(code)s)""", w)
        for c in rows["coding_case"]:
            cur.execute("""INSERT INTO coding_case (problem_id, version, case_no, size_group, input, expected, is_sample,
                             in_grading_set, kills)
                           VALUES (%(problem_id)s,%(version)s,%(case_no)s,%(size_group)s,%(input)s,%(expected)s,%(is_sample)s,
                             %(in_grading_set)s,%(kills)s)""", c)
        if approve and want in ("validated", "approved"):
            cur.execute("UPDATE coding_problem SET status='validated', validated_at=now() WHERE problem_id=%s AND version=%s",
                        (p["problem_id"], p["version"]))
            if want == "approved":
                cur.execute("""UPDATE coding_problem SET status='approved', approved_by=%s, approved_at=now()
                               WHERE problem_id=%s AND version=%s""", (SYSTEM_AUTO, p["problem_id"], p["version"]))


def load_pool(conn: psycopg.Connection) -> list[str]:
    """data/problems.json 21문제를 DB에 적재(이미 있으면 건너뜀). 오답 코드 원문은 data/wrong_codes.json."""
    from interview_app.s1.engine import config as EC
    wc = json.loads((EC.ROOT / "data" / "wrong_codes.json").read_text(encoding="utf-8"))["wrongs"]
    done = []
    for pid in PR.all_problems():
        save_problem(conn, rows_for(PR.get(pid), wc))
        done.append(pid)
    return done
