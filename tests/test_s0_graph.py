"""S0 서브그래프(qualify → retrieve → score → ⏸ hr_screen → save_decision)를 PostgresSaver·실제 DB·가짜 LLM으로.
S0_TEST_URL 필요."""
import pytest

from interview_app.config import load_settings
from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.s0.graph import GraphVersionMismatch, build_s0_graph, resume, run_config, start
from conftest import needs_db
from test_s0_flow import make_router, reply_hold

pytestmark = needs_db
S = load_settings()


class OtherVersion:
    def get(self, key):
        return "s0-other" if key == "screening.graph_version" else S.get(key)


def status(url, app):
    with connect(url) as c:
        return c.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0]


def decisions(url, app):
    with connect(url) as c:
        return c.execute("SELECT decision, decided_by FROM screening_decisions WHERE application_id=%s ORDER BY decision_id",
                         (app,)).fetchall()


def human(kind="pass"):
    return {"phase": "HR1", "decision": kind, "decided_by": "담당관A", "reason": "서류 확인 완료"}


def waiting(graph, app):
    return graph.get_state(run_config(S, app)).next


def build(url, saver, router=None):
    return build_s0_graph(S, connect=lambda: connect(url), router=router or make_router(reply_hold)[0], checkpointer=saver)


def start_waiting(url, new_app, base="T01_kim", router=None):
    app = new_app(base)
    with open_checkpointer(url) as saver:
        g = build(url, saver, router)
        out = start(g, S, app, consent_overseas=True)
        assert waiting(g, app) == ("hr_screen",)
    return app, out


def test_runs_to_hr_screen_and_waits_without_changing_status(s0_db_url, new_app):
    app, out = start_waiting(s0_db_url, new_app)
    assert status(s0_db_url, app) == "submitted"                  # 결정 전에는 상태 그대로
    assert out["screening_id"] is not None and decisions(s0_db_url, app) == []
    with connect(s0_db_url) as c:
        n = c.execute("SELECT count(*) FROM screening_evaluations WHERE application_id=%s", (app,)).fetchone()[0]
    assert n == 1


def test_pass_after_reconnect_ends_graph_and_moves_status(s0_db_url, new_app):
    app, _ = start_waiting(s0_db_url, new_app)
    with open_checkpointer(s0_db_url) as saver:                   # 연결을 닫았다 다시 열어도 이어진다 (NFR-03)
        g = build(s0_db_url, saver)
        out = resume(g, S, app, human("pass"))
        assert waiting(g, app) == ()
    assert out["hr_outcome"] == "pass" and out["handoff_id"] == str(app)
    assert status(s0_db_url, app) == "coding_waiting"             # 합격 → handoff(결핍 가치 없음으로라도 저장) → 코딩 대기
    with connect(s0_db_url) as c:
        h = c.execute("SELECT weak_value, flags FROM handoff WHERE application_id=%s", (app,)).fetchone()
    assert h is not None and h[0] is None and "hyde_failed" in h[1]       # 가짜 LLM은 HyDE를 못 만들고, 임베더도 없다
    assert decisions(s0_db_url, app) == [("pass", "담당관A")]


def test_reject_ends_graph(s0_db_url, new_app):
    app, _ = start_waiting(s0_db_url, new_app, "T02_lee")
    with open_checkpointer(s0_db_url) as saver:
        resume(build(s0_db_url, saver), S, app, human("reject"))
    assert status(s0_db_url, app) == "screen_rejected"


def test_wrong_phase_or_shape_is_ignored_and_recorded_in_flags(s0_db_url, new_app):
    app, _ = start_waiting(s0_db_url, new_app)
    with open_checkpointer(s0_db_url) as saver:
        g = build(s0_db_url, saver)
        out = resume(g, S, app, {**human("pass"), "phase": "S3"})        # 다른 단계 사건
        assert waiting(g, app) == ("hr_screen",) and any("ignored_resume" in f for f in out["flags"])
        out = resume(g, S, app, {"decision": "pass"})                    # phase·사유·결정자 없음
        assert waiting(g, app) == ("hr_screen",)
        resume(g, S, app, {**human("pass"), "decided_by": "system:hold_expired"})   # 사람이 시스템 결정자를 쓸 수 없음
        assert waiting(g, app) == ("hr_screen",)
    assert status(s0_db_url, app) == "submitted" and decisions(s0_db_url, app) == []


def test_hold_returns_to_hr_screen_then_pass(s0_db_url, new_app):
    app, _ = start_waiting(s0_db_url, new_app, "B07_choi")
    with open_checkpointer(s0_db_url) as saver:
        g = build(s0_db_url, saver)
        resume(g, S, app, human("hold"))
        assert waiting(g, app) == ("hr_screen",) and status(s0_db_url, app) == "submitted"
        resume(g, S, app, human("pass"))
        assert waiting(g, app) == ()
    assert [d for d, _ in decisions(s0_db_url, app)] == ["hold", "pass"]


def test_hold_expired_resume_before_deadline_is_refused_by_db(s0_db_url, new_app):
    app, _ = start_waiting(s0_db_url, new_app)
    with open_checkpointer(s0_db_url) as saver:
        g = build(s0_db_url, saver)
        resume(g, S, app, human("hold"))
        out = resume(g, S, app, {"phase": "HR1", "hold_expired": True})
        assert "save_decision:HOLD_NOT_EXPIRED" in out["flags"] and waiting(g, app) == ("hr_screen",)
    assert status(s0_db_url, app) == "submitted"


def test_hold_expired_resume_after_deadline_rejects_as_system(s0_db_url, new_app):
    app, _ = start_waiting(s0_db_url, new_app)
    with open_checkpointer(s0_db_url) as saver:
        g = build(s0_db_url, saver)
        resume(g, S, app, human("hold"))
        with connect(s0_db_url) as c:
            c.execute("UPDATE hiring_policy SET hold_days=0")         # 기간은 DB 설정 한 곳. 테스트에서만 0
        try:
            resume(g, S, app, {"phase": "HR1", "hold_expired": True})
        finally:
            with connect(s0_db_url) as c:
                c.execute("UPDATE hiring_policy SET hold_days=3")
        assert waiting(g, app) == ()
    assert status(s0_db_url, app) == "screen_rejected"
    assert decisions(s0_db_url, app)[-1] == ("reject", "system:hold_expired")


def test_graph_version_is_checked_on_resume(s0_db_url, new_app):
    app, _ = start_waiting(s0_db_url, new_app)
    with open_checkpointer(s0_db_url) as saver:
        g = build(s0_db_url, saver)
        with pytest.raises(GraphVersionMismatch):
            resume(g, OtherVersion(), app, human("pass"))
    assert status(s0_db_url, app) == "submitted"


def test_recursion_limit_comes_from_settings():
    assert run_config(S, 1)["recursion_limit"] == S.get("screening.recursion_limit")
    assert run_config(S, 7)["configurable"]["thread_id"] == "7"        # thread_id = application_id
