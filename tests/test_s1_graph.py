"""S1 서브그래프를 실제 DB·PostgresSaver·실제 샌드박스 검증·가짜 LLM으로. S0_TEST_URL 필요."""
import json
import random

import psycopg
import pytest

from interview_app.config import load_settings
from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s0.decide import save_decision
from interview_app.s0.invite import issue_invite, start_with_token
from interview_app.s0.schemas import HrDecision
from interview_app.s1 import exam
from interview_app.s1.engine import problems as PR
from interview_app.s1.graph import GraphVersionMismatch, build_s1_graph, resume, run_config, start
from interview_app.s1.llm import S1LLM
from interview_app.s1.problem_store import load_pool
from conftest import needs_db

pytestmark = needs_db
S = load_settings()
CT2 = {"phase": "CT", "event": "ct2_done"}
CT3 = {"phase": "CT", "event": "ct3_done"}

SOLUTION = "import sys\ndata = sys.stdin.read().split()\nn = int(data[0])\nprint(sum(int(x) for x in data[1:1 + n]))\n"
SPEC = {
    "title": "수열의 합", "statement": "정수 n개가 주어질 때 합을 구한다.", "input": "첫 줄 n, 둘째 줄 n개의 정수", "output": "합",
    "samples": [{"input": "3\n1 2 3\n", "output": "6"}, {"input": "2\n-1 5\n", "output": "4"}],
    "solution": SOLUTION,
    "solution2": "import sys\nfrom functools import reduce\nd = sys.stdin.read().split()\nn = int(d[0])\nprint(reduce(lambda a, b: a + b, map(int, d[1:1 + n]), 0))\n",
    "brute": "import sys\nd = sys.stdin.read().split()\nn = int(d[0])\nt = 0\nfor i in range(n):\n    t += int(d[1 + i])\nprint(t)\n",
    "generator": "def generate(rng, size):\n    n = rng.randint(1, size * 3)\n    return str(n) + '\\n' + ' '.join(str(rng.randint(-10, 10)) for _ in range(n)) + '\\n'\n",
    "validator": "def validate(s):\n    L = s.split('\\n')\n    n = int(L[0])\n    assert len(L[1].split()) == n\n",
    "wrongs": [
        {"name": "음수 무시", "code": "import sys\nd = sys.stdin.read().split()\nn = int(d[0])\nprint(sum(x for x in map(int, d[1:1 + n]) if x > 0))\n"},
        {"name": "마지막 원소 누락", "code": "import sys\nd = sys.stdin.read().split()\nn = int(d[0])\nprint(sum(map(int, d[1:n])))\n"},
    ],
}


def reply_for(spec=SPEC):
    def reply(prompt):
        if '"solution2"' in prompt:
            return json.dumps(spec, ensure_ascii=False)
        if '"band"' in prompt:
            return json.dumps({"band": "상", "reason": "점수가 높음"})
        if '{"q3":' in prompt:
            return json.dumps({"q3": {"readability": "읽기 쉽습니다.", "skill": {"level": "상", "reason": "맞음"}}, "summary": {"algorithms": ["구현"], "weakness_tags": []}})
        if "코드 검사 전문가" in prompt:
            return json.dumps({"q1": {"note": "보완", "cited_lines": [1]}, "q2": {"note": "", "cited_lines": [999]}, "weakness_tags": ["구현 정확성"]})
        if "코드 리뷰어" in prompt:
            return json.dumps({"q1": {"readability": "좋음", "skill": {"level": "상", "reason": "r"}}, "q2": {"readability": "좋음", "skill": {"level": "중", "reason": "r"}},
                               "summary": {"algorithms": ["이진 탐색"], "failed_groups": "없음", "weakness_tags": ["시간 복잡도"], "strengths": ["경계 처리"]}})
        return "이 지원자는 배열을 훑으며 누적하는 단위 코드 설명서 같은 글을 쓴다."          # HyDE
    return reply


def make_llm(reply, onprem_reply=None):
    routers = {}
    for t in ("quick", "default", "complex"):
        ext = FakeProvider(reply, name="ext", model=f"fake-{t}", is_onprem=False)
        on = FakeProvider(onprem_reply or (lambda p: "{}"), name="on", model="fake-on", is_onprem=True)
        routers[t] = LLMRouter(S, external=ext, onprem=on)
    return S1LLM(S, routers=routers, onprem=routers["quick"].onprem), routers


@pytest.fixture(scope="module", autouse=True)
def pool(s0_db_url):
    with psycopg.connect(s0_db_url) as c:
        load_pool(c)


@pytest.fixture
def took_exam(conn, new_app):
    """1·2번을 모범 풀이로 제출한 지원 건 (코딩 세션 생성까지 거침)."""
    def make(base="T01_kim", score_q12=True):
        app = new_app(base)
        assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
        conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
        start_with_token(conn, issue_invite(conn, app, "담당관A"), str(app), "t")
        exam.start_exam(conn, app, random.Random(5))
        if score_q12:
            for slot in (1, 2):
                a = exam.attempt_of(conn, app, slot)
                exam.submit(conn, S, app, slot, "python", PR.get(a["problem_id"])["ref_python"], "설명")
        return app
    return make


def graph_for(url, saver, llm):
    return build_s1_graph(S, connect=lambda: connect(url), llm=llm, embedder=None, checkpointer=saver)


def waiting(g, app):
    return g.get_state(run_config(S, app)).next


def run_to_ct3(url, app, llm):
    with open_checkpointer(url) as saver:
        g = graph_for(url, saver, llm)
        start(g, S, app, "BE")
        assert waiting(g, app) == ("wait_ct2",)
        out = resume(g, S, app, CT2)
        return g, out


def test_happy_path_generates_verifies_assigns_and_finalizes(s0_db_url, conn, took_exam):
    app = took_exam()
    llm, routers = make_llm(reply_for())
    with open_checkpointer(s0_db_url) as saver:
        g = graph_for(s0_db_url, saver, llm)
        start(g, S, app, "BE")
        assert waiting(g, app) == ("wait_ct2",)
        out = resume(g, S, app, CT2)
        assert waiting(g, app) == ("S1.wait_ct_end",) and out["q3"] == {"source": "llm", "pid": f"llm-{app}"}
        assert out["level"] == "L5" and out["fallback_flags"] == []                     # 1·2번 100점 → 골드 2
        p = conn.execute("SELECT origin, status, grade, slot FROM coding_problem WHERE problem_id=%s", (f"llm-{app}",)).fetchone()
        assert p == ("ai_live", "validated", "L5", 3)
        a3 = exam.attempt_of(conn, app, 3)
        assert a3["problem_id"] == f"llm-{app}"
        assert exam.submit(conn, S, app, 3, "python", SOLUTION)["pass"] == 100            # 3번 응시 (서버 채점)
        out = resume(g, S, app, CT3)
        assert waiting(g, app) == ()
    fin = out["final"]
    assert fin["q3score"] == 100 and fin["band"] == "상" and fin["band_how"] == "llm"
    r = conn.execute("""SELECT q1_partial, q2_partial, q3_base_grade, q3_grade, q3_scaled, s1_llm_calls, hyde_variant, interview_band,
                               related_doc_ids, fallback_flags, score_table_version FROM coding_result r
                        JOIN coding_session s USING (session_id) WHERE s.application_id=%s""", (app,)).fetchone()
    assert (r[0], r[1], r[2], r[3], r[4]) == (100, 100, "L5", "L5", 100) and r[6] == "D2" and r[7] == "상"
    assert 0 < r[5] <= S.get("coding.s1_llm_limit") and r[9] == []
    tiers = {t for (t,) in conn.execute("SELECT tier FROM company_docs WHERE doc_id = ANY(%s)", (r[8],))}
    assert tiers <= {3}                                                                      # 출제 입력은 tier 3 문서만 (CT-19)
    assert conn.execute("""SELECT count(*) FROM coding_review v JOIN coding_attempt a USING (attempt_id) JOIN coding_session s USING (session_id)
                           WHERE s.application_id=%s""", (app,)).fetchone()[0] == 3
    assert conn.execute("SELECT ended_at IS NOT NULL FROM coding_session WHERE application_id=%s", (app,)).fetchone()[0]
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "coding"   # 상태는 이 그래프가 안 바꿈


def test_prompts_to_the_generator_never_contain_hyde_or_candidate_code(s0_db_url, conn, took_exam):
    app = took_exam()
    llm, routers = make_llm(reply_for())
    run_to_ct3(s0_db_url, app, llm)
    gen_prompts = [c for c in routers["complex"].external.calls if '"solution2"' in c]
    assert gen_prompts
    hyde_text = "이 지원자는 배열을 훑으며 누적하는"
    for p in gen_prompts:
        assert hyde_text not in p                                                              # HyDE는 검색에만 (CT-16)
    code = exam.slot_result(conn, app, 1)["code"]
    assert code.strip()[:40] not in "".join(gen_prompts)                                       # 지원자 코드 원문 없음


def test_two_failed_generations_fall_back_to_the_pool_problem(s0_db_url, conn, took_exam):
    app = took_exam()
    bad = dict(SPEC, wrongs=[SPEC["wrongs"][0]])                                              # 오답 1개 → 검증 실패
    llm, _ = make_llm(reply_for(bad))
    g, out = run_to_ct3(s0_db_url, app, llm)
    assert out["q3"] == {"source": "fallback", "pid": "q3-L5"} and "llm_verify_failed" in out["fallback_flags"]
    assert len(out["verify_errors"]) == 2
    assert exam.attempt_of(conn, app, 3)["problem_id"] == "q3-L5"


def test_llm_outage_everywhere_still_finishes_with_fallbacks(s0_db_url, conn, took_exam):
    app = took_exam()

    def down(prompt):
        raise LLMError("down")

    llm, _ = make_llm(down, down)
    g, out = run_to_ct3(s0_db_url, app, llm)
    flags = set(out["fallback_flags"])
    assert {"review_failed", "hyde_failed", "llm_verify_failed"} <= flags                    # 그래프는 멈추지 않고 대체 경로
    assert out["q3"]["source"] == "fallback"


def test_auth_error_stops_the_graph(s0_db_url, took_exam):
    app = took_exam()

    def denied(prompt):
        raise AuthError("401")

    llm, _ = make_llm(denied)
    with open_checkpointer(s0_db_url) as saver:
        g = graph_for(s0_db_url, saver, llm)
        start(g, S, app, "BE")
        with pytest.raises(AuthError):
            resume(g, S, app, CT2)


def test_wrong_phase_events_are_ignored_and_recorded(s0_db_url, took_exam):
    app = took_exam()
    llm, _ = make_llm(reply_for())
    with open_checkpointer(s0_db_url) as saver:
        g = graph_for(s0_db_url, saver, llm)
        start(g, S, app, "BE")
        out = resume(g, S, app, {"phase": "S3", "event": "ct2_done"})
        assert waiting(g, app) == ("wait_ct2",) and any("ignored_event" in f for f in out["event_flags"])
        out = resume(g, S, app, {"phase": "CT", "event": "ct3_done"})                        # 단계는 맞지만 다른 사건
        assert waiting(g, app) == ("wait_ct2",)


def test_graph_version_is_checked_on_resume(s0_db_url, took_exam):
    app = took_exam()
    llm, _ = make_llm(reply_for())

    class Other:
        def get(self, k):
            return "s1-other" if k == "coding.graph_version" else S.get(k)

    with open_checkpointer(s0_db_url) as saver:
        g = graph_for(s0_db_url, saver, llm)
        start(g, S, app, "BE")
        with pytest.raises(GraphVersionMismatch):
            resume(g, Other(), app, CT2)


def test_skipped_third_question_scores_zero_start_score(s0_db_url, conn, took_exam):
    app = took_exam()
    llm, _ = make_llm(reply_for())
    with open_checkpointer(s0_db_url) as saver:
        g = graph_for(s0_db_url, saver, llm)
        start(g, S, app, "BE")
        resume(g, S, app, CT2)
        out = resume(g, S, app, CT3)                                                          # 3번을 풀지 않고 종료
    assert out["final"]["q3_partial"] == 0 and out["final"]["q3score"] == 60                   # L5 시작 점수 + 0
    assert out["final"]["review_q3"] is None


def test_recursion_limit_comes_from_settings():
    assert run_config(S, 3)["recursion_limit"] == S.get("coding.recursion_limit")
