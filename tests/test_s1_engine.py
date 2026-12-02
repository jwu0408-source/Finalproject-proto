"""S1 채점 엔진(coding_lab 복사본)과 문제 풀 DB 적재. 앞부분은 DB 없이(Python·Java 실제 실행), 뒷부분은 S0_TEST_URL."""
import json

import pytest

from interview_app.s1.engine import critic_rule as CR
from interview_app.s1.engine import problems as PR
from interview_app.s1.engine import sandbox as SB
from interview_app.s1.engine import java_runner
from interview_app.s1.problem_store import compose_statement, load_pool, parse_statement, rows_for
from conftest import needs_db


def test_reference_python_solutions_pass_server_grading():
    for pid in ("m1", "m2-sjf", "q3-L3"):
        P = PR.get(pid)
        r = SB.judge_all("python", P["ref_python"], P["mode"], list(PR.cases(pid)), P["limit_ms"])
        assert r["grade"]["pass"] == 100, pid


@pytest.mark.skipif(not java_runner.available(), reason="JDK 없음")
def test_reference_java_solution_passes_func_mode_grading():
    P = PR.get("m2")
    r = SB.judge_all("java", P["ref_java"], P["mode"], list(PR.cases("m2")), P["limit_ms"], P.get("java_call"))
    assert r["grade"]["pass"] == 100


def test_hang_error_and_compile_error_verdicts():
    cs = list(PR.cases("m1"))[:2]
    assert [c["v"] for c in SB.judge_all("python", "while True: pass\n", "stdin", cs, 500)["cases"]] == ["TLE", "TLE"]
    assert SB.judge_all("python", "raise ValueError(1)\n", "stdin", cs, 500)["grade"]["cnt"]["RE"] == 2
    assert SB.judge_all("python", "def x(:\n", "stdin", cs, 500)["grade"]["cnt"]["CE"] == 2


def test_public_view_hides_answers():
    v = PR.public_view(PR.get("m1"))
    assert not {"ref_python", "ref_java", "cases", "tier_label", "type", "gen", "verify"} & set(v)


def _res(pid, fail_sizes=(), verdict="W", partial=None):
    cs = list(PR.cases(pid))
    v = [verdict if c["size"] in fail_sizes else "A" for c in cs]
    return {"pid": pid, "verdicts": v, "partial": partial if partial is not None else (100 if not fail_sizes else 70)}


def test_critic_rule_b_plan():
    t1 = PR.get("m1")["type"]
    unit = lambda t: {"kind": "unit", "types": [t]}      # noqa: E731
    all_types = {t1, PR.get("m2-sjf")["type"], "dp"}
    assert not CR.check({"1": _res("m1"), "2": _res("m2-sjf")}, [unit("dp")], all_types, "lt100", "unit")["run"]   # 모두 100점 → 생략
    r12 = {"1": _res("m1", (3, 4)), "2": _res("m2-sjf")}
    assert not CR.check(r12, [unit(t1)], all_types, "lt100", "unit")["run"]                                         # 유형 겹침 → 생략
    c = CR.check(r12, [unit("dp")], {"dp"}, "lt100", "unit")                                                        # 안 겹침 → critic
    assert c["run"] and c["needs_unit_types"] == [t1]


def test_statement_roundtrip_keeps_title_sections_and_samples():
    P = PR.get("m2")
    back = parse_statement(compose_statement(P))
    assert back["title"] == P["title"] and back["statement"] == P["statement"].strip()
    assert back["제약"] == list(P["constraints"]) and back["예시"] == list(P["samples"])


def test_rows_for_has_only_db_columns_and_ai_written_origin():
    P = PR.get("m2-camera")                                         # '수집 문제 수정본' 표기 → TRD: 21문제 모두 ai_written
    wc = json.loads((PR_ROOT() / "data" / "wrong_codes.json").read_text(encoding="utf-8"))["wrongs"]
    r = rows_for(P, wc)
    p = r["coding_problem"]
    assert p["origin"] == "ai_written" and p["grade"] == P["level"]
    assert not {"title", "input_desc", "output_desc", "constraints", "samples", "level"} & set(p)
    assert len(r["coding_case"]) == 100 and len(r["coding_wrong_code"]) >= 2


def PR_ROOT():
    from interview_app.s1.engine import config as EC
    return EC.ROOT


@needs_db
def test_pool_loads_into_db_with_triggers_satisfied_and_is_idempotent(conn):
    done = load_pool(conn)
    assert len(done) == 21
    n = conn.execute("SELECT count(*), count(*) FILTER (WHERE status='approved' AND approved_by='system:auto') "
                     "FROM coding_problem WHERE origin <> 'ai_live'").fetchone()                 # 풀 문제만(다른 시험이 같은 DB에 남긴 AI 생성 문제는 세지 않는다)
    assert n == (21, 21)
    assert load_pool(conn) == done                                  # 두 번 불러도 행이 늘지 않음
    assert conn.execute("SELECT count(*) FROM coding_problem WHERE origin <> 'ai_live'").fetchone()[0] == 21
    cases = conn.execute("""SELECT count(*), count(DISTINCT c.problem_id) FROM coding_case c JOIN coding_problem p USING (problem_id)
                            WHERE c.in_grading_set AND p.origin <> 'ai_live'""").fetchone()
    assert cases == (2100, 21)
    sl = dict(conn.execute("SELECT slot, count(*) FROM coding_problem WHERE origin <> 'ai_live' GROUP BY slot").fetchall())
    assert sl == {1: 8, 2: 8, 3: 5}                                  # 1번 8 · 2번 8 · 3번 대체 5(등급마다)
