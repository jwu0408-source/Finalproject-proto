"""코딩 채점 서버 DB 동작: 배정·채점·저장·사건 값. S0_TEST_URL 필요 (Python·Java 실제 실행)."""
import random

import pytest

from interview_app.config import load_settings
from interview_app.s0.decide import save_decision
from interview_app.s0.invite import issue_invite, start_with_token
from interview_app.s0.schemas import HrDecision
from interview_app.s1 import exam
from interview_app.s1.engine import java_runner
from interview_app.s1.engine import problems as PR
from interview_app.s1.problem_store import load_pool
from conftest import needs_db

pytestmark = needs_db
S = load_settings()


@pytest.fixture(scope="module", autouse=True)
def pool(s0_db_url):
    import psycopg
    with psycopg.connect(s0_db_url) as c:
        load_pool(c)


@pytest.fixture
def in_exam(conn, new_app):
    """코딩 세션까지 만들어진 지원 건 (합격 → 코딩 대기 → 링크 발급 → 접속)."""
    def make(base="T01_kim"):
        app = new_app(base)
        assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
        conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        token = issue_invite(conn, app, "담당관A")
        start_with_token(conn, token, str(app), "t")
        return app
    return make


def ref(conn, app, slot, lang="python"):
    a = exam.attempt_of(conn, app, slot)
    return PR.get(a["problem_id"])["ref_python" if lang == "python" else "ref_java"]


def test_exam_needs_a_session(conn, new_app):
    app = new_app()
    with pytest.raises(exam.ExamError) as e:
        exam.start_exam(conn, app)
    assert e.value.code == "NO_SESSION"


def test_assignment_is_idempotent_and_types_differ(conn, in_exam):
    app = in_exam()
    got = exam.start_exam(conn, app, random.Random(1))
    assert set(got) == {1, 2} and got == exam.start_exam(conn, app, random.Random(2))
    t = [exam.attempt_of(conn, app, s)["type"] for s in (1, 2)]
    assert t[0] != t[1]
    assert conn.execute("SELECT count(*) FROM coding_attempt a JOIN coding_session s USING (session_id) WHERE s.application_id=%s",
                        (app,)).fetchone()[0] == 2


def test_public_problem_has_no_answers_or_private_cases(conn, in_exam):
    app = in_exam()
    exam.start_exam(conn, app)
    v = exam.public_problem(conn, app, 1)
    assert v["title"] and v["statement"] and v["mode"] in ("stdin", "func")
    assert not {"answer_python", "answer_java", "ref_python", "cases", "type", "grade", "kills", "brute_force"} & set(v)


def test_reference_solutions_score_full_and_res12_event_shape(conn, in_exam):
    app = in_exam()
    exam.start_exam(conn, app)
    r1 = exam.submit(conn, S, app, 1, "python", ref(conn, app, 1), "내 풀이")
    r2 = exam.submit(conn, S, app, 2, "python", ref(conn, app, 2))
    assert (r1["pass"], r2["pass"]) == (100, 100) and r1["error"] is None
    assert "expected" not in str(r1) and set(r1) == {"pass", "total", "groups", "cnt", "verdicts", "error"}
    ev = exam.res12(conn, app)
    for no in ("1", "2"):
        x = ev[no]
        assert x["partial"] == 100 and not x["skipped"] and x["lang"] == "python" and set(x["verdicts"]) == {"A"}
        assert {"pid", "code", "note", "groups", "cnt", "verdicts", "subs"} <= set(x)
    assert ev["1"]["note"] == "내 풀이"


def test_last_submission_counts_and_all_are_kept(conn, in_exam):
    app = in_exam()
    exam.start_exam(conn, app)
    exam.submit(conn, S, app, 1, "python", ref(conn, app, 1))
    bad = exam.submit(conn, S, app, 1, "python", "print(0)\n")
    assert bad["pass"] < 100
    x = exam.slot_result(conn, app, 1)
    assert x["subs"] == 2 and x["partial"] < 100                       # 마지막 제출이 점수


def test_no_submission_is_skipped_zero(conn, in_exam):
    app = in_exam()
    exam.start_exam(conn, app)
    x = exam.slot_result(conn, app, 2)
    assert x["skipped"] and x["partial"] == 0 and x["subs"] == 0


def test_compile_error_is_reported_without_leaking_cases(conn, in_exam):
    app = in_exam()
    exam.start_exam(conn, app)
    r = exam.submit(conn, S, app, 1, "python", "def x(:\n")
    assert r["cnt"]["CE"] == 100 and r["error"]


def test_unknown_language_and_note_limit(conn, in_exam):
    app = in_exam()
    exam.start_exam(conn, app)
    with pytest.raises(exam.ExamError):
        exam.submit(conn, S, app, 1, "ruby", "puts 1")
    exam.submit(conn, S, app, 1, "python", "print(0)\n", "가" * 5000)
    n = conn.execute("""SELECT max(length(note)) FROM coding_submission""").fetchone()[0]
    assert n == S.get("coding.note_max_chars")


@pytest.mark.skipif(not java_runner.available(), reason="JDK 없음")
def test_java_submission_in_func_mode(conn, in_exam):
    app = in_exam()
    exam.start_exam(conn, app)
    a2 = exam.attempt_of(conn, app, 2)
    r = exam.submit(conn, S, app, 2, "java", PR.get(a2["problem_id"])["ref_java"])
    assert r["pass"] == 100
    assert exam.slot_result(conn, app, 2)["lang"] == "java"
