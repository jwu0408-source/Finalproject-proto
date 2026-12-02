"""화상 면접 도중 창을 닫았을 때 같은 링크로 한 번은 다시 들어온다(계정주 11-16). 두 번째부터는 거절. 실제 DB. S0_TEST_URL 필요."""
import os
import types

import psycopg
import pytest

from interview_app.config import load_settings
from interview_app.pipeline import Pipeline
from interview_app.s0.decide import save_decision
from interview_app.s0.invite import InviteError, issue_invite, start_with_token
from interview_app.s0.schemas import HrDecision
from interview_app.s2 import store as ST
from conftest import needs_db

pytestmark = needs_db
S = load_settings()


def test_one_reentry_while_interview_is_running_then_refused(conn, new_app):
    app = new_app("T01_kim")
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    token = issue_invite(conn, app, "담당관A")
    start_with_token(conn, token, str(app), "t")                                           # 처음 접속: 코딩 시작(used_at 기록)
    conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (app,))
    ST.create_session(conn, S, app, thread_id=f"t{app}", corpus_version="s0test", start_band="중", band_source="coding_result",
                      topic_order=["MED", "DRN"], consent_api=True, q1_source="handoff")
    conn.commit()
    rt = types.SimpleNamespace(settings=S, connect=lambda: psycopg.connect(os.environ["S0_TEST_URL"]))
    P = Pipeline(rt)
    P._reenter.reset(f"app{app}")
    out = P.open_exam(token)
    assert out["resumed"] == "interview" and out["application_id"] == app
    with pytest.raises(InviteError):                                                       # 두 번째는 거절
        P.open_exam(token)
    P._reenter.reset(f"app{app}")
