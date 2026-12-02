"""코딩 채점 서버 쪽 DB 동작 (그래프 밖, 코딩 TRD CT-20·21·23). 6단계 API가 이 함수들을 부른다.

- 1·2번 배정: 승인된 문제 풀에서 무작위, 1·2번 유형 겹침 없음(DB 트리거도 막음). 3번 배정은 S1(그래프)이 한다.
- 채점은 DB의 채점 표본(coding_case in_grading_set 100개)으로, 서버 샌드박스에서만 한다(브라우저에는 판정 색·통과 수만).
- 모든 제출은 coding_submission에 쌓고 마지막 제출이 점수다(제출 횟수 무제한). 부분 점수 = 그룹별 통과율 평균 × 100.
- 이 파일은 LLM을 부르지 않는다. 상태(applications.status)는 바꾸지 않는다.
"""
from __future__ import annotations

import json
import random

import psycopg

from interview_app.config import Settings
from interview_app.s1.engine import sandbox as SB
from interview_app.s1.problem_store import parse_statement

LETTER = {"A": "AC", "W": "WA", "T": "TLE", "R": "RE", "C": "CE"}


class ExamError(Exception):
    """코드는 NO_SESSION · NOT_ASSIGNED · LANGUAGE_UNAVAILABLE 등."""

    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code


def check_language(conn: psycopg.Connection, application_id: int, lang: str) -> None:
    """공고가 허용한 코딩 언어(job_postings.coding_langs, 0039)만 쓸 수 있다."""
    row = conn.execute("SELECT p.coding_langs FROM applications a JOIN job_postings p USING (posting_code) WHERE a.application_id=%s", (application_id,)).fetchone()
    if row is not None and lang not in row[0]:
        raise ExamError("LANGUAGE_UNAVAILABLE", f"이 공고에서는 {', '.join(row[0])} 만 쓸 수 있습니다")


def session_id(conn: psycopg.Connection, application_id: int) -> int:
    row = conn.execute("SELECT session_id FROM coding_session WHERE application_id=%s", (application_id,)).fetchone()
    if not row:
        raise ExamError("NO_SESSION", f"application {application_id}: 코딩 세션이 없습니다(응시 링크 접속 전)")
    return row[0]


def start_exam(conn: psycopg.Connection, application_id: int, rng: random.Random | None = None) -> dict[int, tuple[str, int]]:
    """1·2번 배정. 이미 배정돼 있으면 그대로 돌려준다(재접속·재시도로 행이 늘지 않음)."""
    rng = rng or random.Random()
    sid = session_id(conn, application_id)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT slot, problem_id, version FROM coding_attempt WHERE session_id=%s AND slot IN (1,2)", (sid,))
        have = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
        if len(have) == 2:
            return have
        cur.execute("""SELECT slot, problem_id, version, type FROM coding_problem
                       WHERE slot IN (1,2) AND status='approved' AND origin <> 'ai_live' ORDER BY problem_id""")
        pool: dict[int, list] = {1: [], 2: []}
        for slot, pid, ver, typ in cur.fetchall():
            pool[slot].append((pid, ver, typ))
        if not pool[1] or not pool[2]:
            raise ExamError("EMPTY_POOL", "승인된 1·2번 문제가 없습니다")
        q1 = rng.choice(pool[1])
        q2 = rng.choice([p for p in pool[2] if p[2] != q1[2]] or pool[2])
        for slot, (pid, ver, _) in ((1, q1), (2, q2)):
            cur.execute("""INSERT INTO coding_attempt (session_id, slot, problem_id, version, assigned_reason, started_at)
                           VALUES (%s,%s,%s,%s,%s, now()) ON CONFLICT (session_id, slot) DO NOTHING""",
                        (sid, slot, pid, ver, "문제 풀 무작위 (1·2번 유형 겹침 없음)"))
        cur.execute("SELECT slot, problem_id, version FROM coding_attempt WHERE session_id=%s AND slot IN (1,2)", (sid,))
        return {r[0]: (r[1], r[2]) for r in cur.fetchall()}


def attempt_of(conn: psycopg.Connection, application_id: int, slot: int) -> dict:
    row = conn.execute("""SELECT a.attempt_id, a.problem_id, a.version, p.mode, p.java_call, p.time_limit_ms, p.statement, p.type, p.grade
                          FROM coding_attempt a JOIN coding_session s USING (session_id) JOIN coding_problem p USING (problem_id, version)
                          WHERE s.application_id=%s AND a.slot=%s""", (application_id, slot)).fetchone()
    if not row:
        raise ExamError("NOT_ASSIGNED", f"application {application_id} {slot}번 문제가 배정되지 않았습니다")
    keys = ["attempt_id", "problem_id", "version", "mode", "java_call", "time_limit_ms", "statement", "type", "grade"]
    return dict(zip(keys, row))


def public_problem(conn: psycopg.Connection, application_id: int, slot: int) -> dict:
    """지원자에게 보내는 문제 정보: 제목·지문·입출력·제약·예시·제한 시간. 정답·비공개 케이스·유형·등급은 없다(CT-34)."""
    a = attempt_of(conn, application_id, slot)
    return problem_view(a["statement"], a["mode"], a["time_limit_ms"], slot)


def problem_view(statement: str, mode: str, time_limit_ms: int, slot: int) -> dict:
    """DB 문제 행 → 지원자 문제 화면(순수 함수). 지문에서 나눈 칸(제목·입력·출력·제약·설명·예시)과 모드·제한 시간·번호만 있다 — 유출 검사(tests/problem_leak.py)가 이 함수를 문제 풀 전체에 돌린다."""
    view = parse_statement(statement)
    view.update({"mode": mode, "limit_ms": time_limit_ms, "slot": slot})
    return view


def cases_for(conn: psycopg.Connection, problem_id: str, version: int) -> list[dict]:
    cur = conn.execute("""SELECT input, expected, size_group, kills FROM coding_case
                          WHERE problem_id=%s AND version=%s AND in_grading_set ORDER BY case_no""", (problem_id, version))
    return [{"input": i, "expected": e, "size": s, "kills": k} for i, e, s, k in cur.fetchall()]


def submit(conn: psycopg.Connection, settings: Settings, application_id: int, slot: int, lang: str, code: str, note: str = "",
           on_case=None) -> dict:
    """채점하고 저장한다. 반환은 지원자에게 보여도 되는 것만(통과 수·그룹별·케이스 판정 문자열·컴파일 오류 첫 줄)."""
    if lang not in ("java", "python"):
        raise ExamError("LANGUAGE_UNAVAILABLE", f"지원하지 않는 언어 {lang!r}")
    check_language(conn, application_id, lang)
    a = attempt_of(conn, application_id, slot)
    cases = cases_for(conn, a["problem_id"], a["version"])
    if not cases:
        raise ExamError("NO_CASES", f"{a['problem_id']}: 채점 표본이 없습니다")
    limit = a["time_limit_ms"].get(lang) or a["time_limit_ms"].get("python")
    if on_case:
        on_case(-1, len(cases))
    r = SB.judge_all(lang, code, a["mode"], cases, limit, a["java_call"], on_case)
    g = r["grade"]
    note = (note or "")[:settings.get("coding.note_max_chars")]
    with conn.transaction():
        conn.execute("""INSERT INTO coding_submission (attempt_id, language, code, note, case_verdicts, group_scores, partial_score)
                        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                     (a["attempt_id"], lang, code, note,
                      json.dumps({k: g[k] for k in ("verdicts", "cnt", "pass", "total", "firstErr")}),
                      json.dumps(g["groups"]), g["partial"]))
        conn.execute("UPDATE coding_attempt SET language=%s WHERE attempt_id=%s", (lang, a["attempt_id"]))
    return {"pass": g["pass"], "total": g["total"], "groups": g["groups"], "cnt": g["cnt"], "verdicts": g["verdicts"],
            "error": g.get("firstErr") if g["cnt"]["CE"] else None}


def slot_result(conn: psycopg.Connection, application_id: int, slot: int) -> dict:
    """그래프 사건(res12·q3_result)에 실을 문항 결과 = 마지막 제출. 제출이 없으면 skipped(0점)."""
    a = attempt_of(conn, application_id, slot)
    row = conn.execute("""SELECT language, code, note, case_verdicts, group_scores, partial_score FROM coding_submission
                          WHERE attempt_id=%s ORDER BY submission_id DESC LIMIT 1""", (a["attempt_id"],)).fetchone()
    if not row:
        return {"pid": a["problem_id"], "code": "", "lang": "python", "note": "", "groups": [{"p": 0, "n": 20} for _ in range(5)],
                "partial": 0, "pass": 0, "total": 100, "cnt": {"AC": 0, "WA": 0, "TLE": 0, "RE": 0, "CE": 0},
                "verdicts": "", "skipped": True, "subs": 0}
    lang, code, note, cv, groups, partial = row
    n = conn.execute("SELECT count(*) FROM coding_submission WHERE attempt_id=%s", (a["attempt_id"],)).fetchone()[0]
    return {"pid": a["problem_id"], "code": code, "lang": lang, "note": note or "", "groups": groups, "partial": float(partial),
            "pass": cv["pass"], "total": cv["total"], "cnt": cv["cnt"], "verdicts": cv["verdicts"], "firstErr": cv.get("firstErr"),
            "skipped": False, "subs": n}


def res12(conn: psycopg.Connection, application_id: int) -> dict:
    """wait_ct2 재개 값: 1·2번 결과."""
    return {"1": slot_result(conn, application_id, 1), "2": slot_result(conn, application_id, 2)}


def run_samples(conn: psycopg.Connection, application_id: int, slot: int, lang: str, code: str) -> dict:
    """예제 실행(CAN-010): 공개 예제만 돌려 예제별 입력·기대·내 출력·판정을 돌려준다. 채점에 반영되지 않고 저장도 하지 않는다(제출과 달리 coding_submission에 쌓지 않음).
    비공개 케이스·정답은 쓰지도 보내지도 않는다."""
    if lang not in ("java", "python"):
        raise ExamError("LANGUAGE_UNAVAILABLE", f"지원하지 않는 언어 {lang!r}")
    check_language(conn, application_id, lang)
    a = attempt_of(conn, application_id, slot)
    shown = parse_statement(a["statement"]).get("예시") or []
    if not shown:
        raise ExamError("NO_EXAMPLES", f"{a['problem_id']}: 공개 예제가 없습니다")
    func = a["mode"] != "stdin"
    cases = [{"input": json.dumps(s["args"]) if func else s["input"], "expected": s["output"], "size": 1} for s in shown]
    limit = a["time_limit_ms"].get(lang) or a["time_limit_ms"].get("python")
    res = SB.judge_all(lang, code, a["mode"], cases, limit, a["java_call"])
    return {"cases": [{"input": c["input"], "expected": c["expected"], "output": (x.get("out") or "")[:2000], "verdict": x["v"],
                       "error": (x.get("err") or "")[:600] or None, "ms": x.get("ms")} for c, x in zip(cases, res["cases"])]}


def result_summary(conn: psycopg.Connection, application_id: int) -> list[dict]:
    """코딩을 마친 뒤 결과 화면(CAN-010): 문항별 마지막 제출의 통과 수·그룹별 통과·언어와 제출 횟수. 등급·환산 점수·정답은 없다."""
    out = []
    for slot, n, lang, verdicts, groups in conn.execute(
            """SELECT a.slot, count(sub.submission_id), (array_agg(sub.language ORDER BY sub.submission_id DESC))[1],
                      (array_agg(sub.case_verdicts ORDER BY sub.submission_id DESC))[1], (array_agg(sub.group_scores ORDER BY sub.submission_id DESC))[1]
               FROM coding_attempt a JOIN coding_session s USING (session_id) LEFT JOIN coding_submission sub ON sub.attempt_id = a.attempt_id
               WHERE s.application_id=%s GROUP BY a.slot ORDER BY a.slot""", (application_id,)).fetchall():
        v = verdicts or {}
        out.append({"slot": slot, "submissions": n, "language": lang, "pass": v.get("pass", 0) if n else 0, "total": v.get("total", 0) if n else 0,
                    "groups": [{"p": g.get("p"), "n": g.get("n")} for g in (groups or [])] if n else []})
    return out


def practice_on_problem(conn: psycopg.Connection, problem_id: str, version: int, lang: str, code: str, *, grading: bool) -> dict:
    """관리자 미리 풀기(ADM-035): 지원자가 받는 문제를 같은 채점으로 풀어 본다. 응시 기록·통계·coding_submission에 쓰지 않는다(읽기만).
    grading=False면 공개 예제만, True면 채점 표본 전체를 돌리고 틀린 케이스 최대 3개(입력·기대·내 출력)를 돌려준다. 관리자 전용이라 비공개 케이스를 보여도 된다."""
    if lang not in ("java", "python"):
        raise ExamError("LANGUAGE_UNAVAILABLE", f"지원하지 않는 언어 {lang!r}")
    row = conn.execute("SELECT mode, java_call, time_limit_ms, statement FROM coding_problem WHERE problem_id=%s AND version=%s", (problem_id, version)).fetchone()
    if not row:
        raise ExamError("NOT_FOUND", f"{problem_id} v{version} 문제가 없습니다")
    mode, java_call, tl, statement = row
    limit = tl.get(lang) or tl.get("python")
    func = mode != "stdin"
    if grading:
        cases = cases_for(conn, problem_id, version)
        if not cases:
            raise ExamError("NO_CASES", f"{problem_id}: 채점 표본이 없습니다")
    else:
        shown = parse_statement(statement).get("예시") or []
        cases = [{"input": json.dumps(s["args"]) if func else s["input"], "expected": s["output"], "size": 1} for s in shown]
    res = SB.judge_all(lang, code, mode, cases, limit, java_call)
    g = res["grade"]
    wrong = [{"case_no": i + 1, "verdict": x["v"], "input": cases[i]["input"][:600], "expected": cases[i]["expected"][:300], "output": (x.get("out") or "")[:300], "error": (x.get("err") or "")[:300] or None}
             for i, x in enumerate(res["cases"]) if x["v"] != "AC"][:3]
    return {"grading": grading, "pass": g["pass"], "total": g["total"], "groups": g["groups"], "cnt": g["cnt"], "wrong": wrong, "error": g.get("firstErr")}
