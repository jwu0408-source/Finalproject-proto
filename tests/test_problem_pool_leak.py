"""문제 풀 전체(1·2번 m1~m2-*, 3번 대체 q3-L1~L5)를 **하나씩** 돌며, 지원자에게 나가는 문제 화면에 모범 답안·비공개 케이스·등급·유형 표시가 없는지 직접 확인한다 (CT-34).
단어 일치 검사가 아니다: 정상 표현(예: 함수형 문제의 '`solution` 함수를 완성하라')이 있는 문제도 통과해야 하고, 실제 정답 코드·케이스가 새면 잡아야 한다. 문제를 빼거나 건너뛰지 않는다. S0_TEST_URL 필요."""
import copy

import pytest

from interview_app.s1 import exam
from interview_app.s1.engine import problems as PR
from problem_leak import PUBLIC_KEYS, problem_leaks
from conftest import needs_db
from test_s1_graph import pool  # noqa: F401  (문제 풀 적재 고정물)

pytestmark = needs_db
POOL_IDS = sorted(PR.all_problems())


def public_view_of(conn, pid):
    """지원자 화면과 같은 코드(exam.problem_view)로 DB 문제 행에서 문제 화면을 만든다."""
    row = conn.execute("SELECT statement, mode, time_limit_ms, slot FROM coding_problem WHERE problem_id=%s ORDER BY version DESC LIMIT 1", (pid,)).fetchone()
    assert row, f"{pid}: 문제 풀 적재 안 됨"
    return exam.problem_view(row[0], row[1], row[2], row[3])


def test_pool_is_the_whole_problem_set():
    assert len(POOL_IDS) == 21 and {"m1", "m2", "q3-L1", "q3-L5"} <= set(POOL_IDS)                       # 문제를 빼지 않았다(m2 포함)


@pytest.mark.parametrize("pid", POOL_IDS)
def test_applicant_view_of_every_pool_problem_has_no_answer_hidden_case_grade_or_type(conn, pid):
    view = public_view_of(conn, pid)
    assert set(view) <= PUBLIC_KEYS and {"title", "statement", "예시"} <= set(view) | {"statement"}
    assert problem_leaks(view, PR.get(pid)) == [], pid


def test_m2_mentions_the_function_name_solution_and_that_is_not_a_leak(conn):
    """m2 지문의 'solution'은 함수형 문제의 함수 이름 요구('solution 함수를 완성하라')다. 모범 답안·정답 코드가 아니다."""
    view = public_view_of(conn, "m2")
    assert "solution 함수를 완성하라" in view["statement"] or "solution" in view["statement"]
    assert problem_leaks(view, PR.get("m2")) == []
    assert PR.get("m2")["ref_python"].strip() not in view["statement"]


def test_the_checker_catches_real_leaks_in_every_category(conn):
    """검사가 실제로 유출을 잡는지(음성 시험): 정답 코드·비공개 케이스·등급·유형·허용되지 않은 칸을 일부러 넣는다."""
    pid = "m1"
    ref = PR.get(pid)
    base = public_view_of(conn, pid)
    assert problem_leaks(base, ref) == []
    code_line = max((ln for ln in ref["ref_python"].splitlines() if len(ln.strip()) >= 20), key=len)
    cases = [
        ({"ref_python": ref["ref_python"]}, "허용되지 않은 칸"),
        ({"statement": base["statement"] + "\n" + code_line}, "ref_python"),
        ({"statement": base["statement"] + f"\n{ref['cases'][0]['hash']}"}, "비공개 케이스 hash"),
        ({"statement": base["statement"] + f"\n{ref['cases'][0]['seed']}"}, "비공개 케이스 seed"),
        ({"statement": base["statement"] + f"\n{ref['tier_label']}"}, "등급 표시"),
        ({"statement": base["statement"] + f"\n{PR.TYPE_NAMES[ref['type']]}"}, "유형 이름"),
        ({"hidden_cases": [c["expected"] for c in ref["cases"]]}, "허용되지 않은 칸"),
    ]
    for patch, expect in cases:
        v = copy.deepcopy(base)
        v.update(patch)
        got = problem_leaks(v, ref)
        assert got and any(expect in g for g in got), (patch.keys(), got)
