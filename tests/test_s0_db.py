"""S0: 담당관 결정 저장 · 보류 만료 · 응시 링크 (실제 DB 0031). S0_TEST_URL 필요."""
import pytest
from pydantic import ValidationError

from interview_app.s0.decide import HOLD_EXPIRED_BY, expire_hold, expired_hold_ids, save_decision
from interview_app.s0.invite import InviteError, hash_token, issue_invite, start_with_token
from interview_app.s0.schemas import HrDecision
from conftest import needs_db

pytestmark = needs_db


def decision(kind="pass", **kw):
    base = dict(phase="HR1", decision=kind, decided_by="담당관A", reason="요건 충족", evaluation_id=None)
    return HrDecision(**{**base, **kw})


def status(conn, app_id):
    return conn.execute("SELECT status FROM applications WHERE application_id=%s", (app_id,)).fetchone()[0]


# ── 재개 값 스키마 ─────────────────────────────────────────
def test_resume_value_needs_phase_and_reason_and_human_decider():
    with pytest.raises(ValidationError):
        decision(phase="S3")
    with pytest.raises(ValidationError):
        decision(reason="  ")
    with pytest.raises(ValidationError):
        decision(decided_by="system:hold_expired")        # 시스템 결정자는 사람이 낼 수 없다
    with pytest.raises(ValidationError):
        decision(kind="maybe")


# ── save_decision ──────────────────────────────────────────
def test_pass_records_decision_and_moves_status_together(conn, new_app):
    app = new_app()
    r = save_decision(conn, app, decision("pass"))
    assert r.flag is None and r.status == "screen_passed"
    assert status(conn, app) == "screen_passed"
    n = conn.execute("SELECT count(*) FROM screening_decisions WHERE application_id=%s", (app,)).fetchone()[0]
    assert n == 1


def test_reject_moves_to_screen_rejected(conn, new_app):
    app = new_app("T02_lee")
    assert save_decision(conn, app, decision("reject")).status == "screen_rejected"


def test_hold_keeps_submitted_and_a_later_decision_is_allowed(conn, new_app):
    app = new_app("B07_choi")
    r = save_decision(conn, app, decision("hold"))
    assert r.status == "submitted" and r.flag is None
    assert save_decision(conn, app, decision("pass")).status == "screen_passed"
    n = conn.execute("SELECT count(*) FROM screening_decisions WHERE application_id=%s", (app,)).fetchone()[0]
    assert n == 2                                          # 결정은 고치지 않고 쌓는다


def test_db_trigger_error_becomes_flag_and_nothing_is_written(conn, new_app):
    app = new_app()
    assert save_decision(conn, app, decision("reject")).status == "screen_rejected"
    r = save_decision(conn, app, decision("pass"))         # 이미 끝난 건에는 1차 결정을 더 못 넣음
    assert r.flag == "DECISION_WRONG_STATUS" and r.decision_id is None
    n = conn.execute("SELECT count(*) FROM screening_decisions WHERE application_id=%s", (app,)).fetchone()[0]
    assert n == 1 and status(conn, app) == "screen_rejected"


def test_evaluation_of_another_application_is_refused(conn, new_app):
    a, b = new_app(), new_app("T02_lee")
    eid = conn.execute("""INSERT INTO screening_evaluations (application_id, rubric_id, rubric_version, prompt_version, verify_status, llm_model)
                          VALUES (%s,'SCR-HRQ',1,'t','failed','test') RETURNING evaluation_id""", (a,)).fetchone()[0]
    conn.commit()
    r = save_decision(conn, b, decision("pass", evaluation_id=eid))
    assert r.flag == "DECISION_OTHER_EVALUATION" and status(conn, b) == "submitted"


# ── 보류 만료 ──────────────────────────────────────────────
def test_hold_not_expired_yet_changes_nothing(conn, new_app):
    app = new_app()
    save_decision(conn, app, decision("hold"))
    r = expire_hold(conn, app)
    assert r.flag == "HOLD_NOT_EXPIRED" and status(conn, app) == "submitted"
    assert app not in expired_hold_ids(conn)


def test_expired_hold_becomes_system_reject(conn, new_app):
    app = new_app("T02_lee")
    save_decision(conn, app, decision("hold"))
    conn.execute("UPDATE hiring_policy SET hold_days=0")   # 기간은 DB 설정 한 곳. 테스트에서만 0으로
    conn.commit()
    try:
        assert app in expired_hold_ids(conn)
        r = expire_hold(conn, app)
        assert r.flag is None and r.status == "screen_rejected"
        who = conn.execute("SELECT decided_by, decision FROM v_latest_decision WHERE application_id=%s", (app,)).fetchone()
        assert who == (HOLD_EXPIRED_BY, "reject")
    finally:
        conn.execute("UPDATE hiring_policy SET hold_days=3")
        conn.commit()


def test_expire_hold_on_a_non_hold_application_is_refused(conn, new_app):
    app = new_app()
    assert expire_hold(conn, app).flag == "HOLD_NOT_EXPIRED"      # 최근 결정이 보류가 아님


# ── 응시 링크 ──────────────────────────────────────────────
def to_coding_waiting(conn, app):
    """handoff 노드(다음 작업) 전까지는 테스트가 합격 후 상태를 직접 만든다."""
    assert save_decision(conn, app, decision("pass")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    conn.commit()


def test_invite_stores_only_hash_and_start_creates_session(conn, new_app):
    app = new_app()
    to_coding_waiting(conn, app)
    token = issue_invite(conn, app, "담당관A")
    assert status(conn, app) == "invite_sent"
    stored = conn.execute("SELECT token_hash FROM coding_invite WHERE application_id=%s", (app,)).fetchone()[0]
    assert stored == hash_token(token) and token not in stored
    got = start_with_token(conn, token, graph_thread_id=str(app), graph_version="t")
    assert got == app and status(conn, app) == "coding"
    row = conn.execute("""SELECT s.graph_thread_id, i.used_at IS NOT NULL FROM coding_session s
                          JOIN coding_invite i USING (application_id) WHERE s.application_id=%s""", (app,)).fetchone()
    assert row == (str(app), True)


def test_reconnect_returns_same_application_without_duplicates(conn, new_app):
    app = new_app("T02_lee")
    to_coding_waiting(conn, app)
    token = issue_invite(conn, app, "담당관A")
    assert start_with_token(conn, token, str(app), "t") == app
    assert start_with_token(conn, token, str(app), "t") == app
    n = conn.execute("SELECT count(*) FROM coding_session WHERE application_id=%s", (app,)).fetchone()[0]
    assert n == 1


def test_wrong_token_is_refused(conn, new_app):
    app = new_app()
    to_coding_waiting(conn, app)
    issue_invite(conn, app, "담당관A")
    with pytest.raises(InviteError) as e:
        start_with_token(conn, "not-the-token", str(app), "t")
    assert e.value.code == "INVITE_INVALID" and status(conn, app) == "invite_sent"


def test_invite_only_once_per_application(conn, new_app):
    app = new_app()
    to_coding_waiting(conn, app)
    issue_invite(conn, app, "담당관A")
    with pytest.raises(InviteError):                        # 재발송 없음 (DB 0031)
        issue_invite(conn, app, "담당관A")


def test_invite_is_refused_before_the_candidate_passed(conn, new_app):
    app = new_app()
    with pytest.raises(InviteError) as e:
        issue_invite(conn, app, "담당관A")
    assert e.value.code in {"INVITE_WRONG_STATUS", "STATUS_TRANSITION"}
