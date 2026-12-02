"""S3 지원자별 그래프: 실제 DB(S2 면접 기록·코딩 기록 포함)·가짜 judge LLM. S0_TEST_URL 필요."""
import json
import re
from pathlib import Path

import pytest

from interview_app.config import load_settings
from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s3 import judge as J
from interview_app.s3.checks import run_checks
from interview_app.s3.graph import build_s3_graph, run
from interview_app.s3.load import load
from conftest import needs_db
from test_s2_graph import ANS, Fake, drive, interview_app, make_graph, start as s2_start, resume as s2_resume  # noqa: F401  (fixture 재사용)
from test_s2_graph import run_config as s2_cfg  # noqa: F401

pytestmark = needs_db
S = load_settings()
ROOT = Path(__file__).resolve().parents[1]


def judge_json(app_items=(1, 3, 4), *, text="멱등 처리를 직접 설계해 근거를 들어 설명했다", conclusion="recommend", reason="직무 역량이 충분해 보인다",
               refs_for_conclusion=None, followups=()):
    q = ANS[:30]
    j = {"tech_strengths": [{"text": text, "refs": [{"src": "turn", "id": "3", "quote": q}], "repeated": False, "algo_types": [], "resume_match": "해당 없음"}],
         "tech_weaknesses": [],
         "nontech": [{"talent_id": "OWN", "label": "드러남", "text": "책임을 지고 끝까지 처리했다", "refs": [{"src": "turn", "id": "1", "quote": ANS[:15]}]}],
         "contradictions": [], "overall": "기술 근거가 분명했고 확인할 점은 크지 않았다", "conclusion": conclusion, "conclusion_reason": reason,
         "conclusion_refs": refs_for_conclusion or [{"src": "turn", "id": "3", "quote": None}, {"src": "turn", "id": "1", "quote": None}],
         "followup_questions": list(followups)}
    return json.dumps(j, ensure_ascii=False)


def s3_router(reply, *, name_ext="anthropic"):
    ext = FakeProvider(reply, name=name_ext, model="fake-judge", is_onprem=False)
    on = FakeProvider(lambda p: "{}", name="ollama", model="fake-on", is_onprem=True)
    return LLMRouter(S, external=ext, onprem=on), ext


@pytest.fixture
def finished(s0_db_url, conn, interview_app):
    """S2를 10문항 끝까지 마친 지원 건 (화상 상태 interview로 올림)."""
    def make(totals=(95,), with_coding=False, posting=None):
        app = interview_app(posting=posting)
        with open_checkpointer(s0_db_url) as saver:
            g, D, router = make_graph(s0_db_url, saver, Fake(totals=totals))
            s2_start(g, S, D, app)
            drive(g, app, [ANS] * 10)
        conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (app,))
        return app
    return make


def run_s3(url, app, router):
    with open_checkpointer(url) as saver:
        g = build_s3_graph(S, connect=lambda: connect(url), router=router, checkpointer=saver)
        return run(g, S, app)


def report(conn, app):
    return conn.execute("""SELECT status, conclusion, conclusion_reason, auto_hold, judge_calls, jsonb_array_length(checks), report_id
                           FROM final_report WHERE application_id=%s""", (app,)).fetchone()


def test_load_reads_everything_without_touching_emotion_tables():
    src = (ROOT / "interview_app" / "s3" / "load.py").read_text(encoding="utf-8") + (ROOT / "interview_app" / "s3" / "judge.py").read_text(encoding="utf-8")
    assert not re.search(r"(?i)(from|join)\s+\w*affect", src)                                  # 설명 글에 이름이 나오는 건 허용, SQL로 읽는 것만 금지
    assert "affect_note" not in src.replace("affect_note", "", 0) or not re.search(r"affect_note\s*[=\[(]", src)


GATE_OK = {"pass": True, "coding_min": 51.0, "coding_grade": "L2", "q3": 80.0, "tech": 90.0, "tech_min": 70.0}


def test_full_report_is_saved_with_refs_and_moves_the_status(s0_db_url, conn, finished, monkeypatch):
    monkeypatch.setattr("interview_app.s3.load._gate", lambda *a, **k: GATE_OK)                # 코딩 기록 없이도 gate 통과 경로를 확인
    app = finished()
    router, ext = s3_router(lambda p: judge_json())
    out = run_s3(s0_db_url, app, router)
    st, concl, reason, auto, calls, nchecks, rid = report(conn, app)
    assert (st, calls, auto) == ("ok", 1, False) and concl == "recommend"
    assert out["report_status"] == "ok" and out["report_id"] == str(rid)
    refs = conn.execute("SELECT section, src, ref_id, talent_id FROM final_report_ref WHERE report_id=%s ORDER BY section, ord, n", (rid,)).fetchall()
    assert ("tech_strength", "turn", "3", None) in refs and ("nontech", "turn", "1", "OWN") in refs and ("conclusion", "turn", "3", None) in refs
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "report_ready"
    assert conn.execute("SELECT node, attempt, provider, min_tier FROM final_report_llm_call WHERE application_id=%s", (app,)).fetchall() == [("judge", 1, "anthropic", 3)]
    assert conn.execute("SELECT count(*) FROM v_final_confidential_external WHERE application_id=%s", (app,)).fetchone()[0] == 0
    d = conn.execute("SELECT conclusion_display, tech_score, coding_q3_score FROM v_final_report_display WHERE application_id=%s", (app,)).fetchone()
    assert d[1] is not None                                                                   # 점수는 원 표에서 읽음
    assert "점수" not in json.dumps(conn.execute("SELECT judge FROM final_report WHERE application_id=%s", (app,)).fetchone()[0], ensure_ascii=False)


def test_judge_prompt_has_no_tier12_text_and_no_applicant_name_or_emotion(s0_db_url, conn, finished):
    app = finished()
    router, ext = s3_router(lambda p: judge_json())
    run_s3(s0_db_url, app, router)
    prompt = ext.calls[0]
    name = conn.execute("SELECT name FROM candidate_pii p JOIN applications a USING (candidate_id) WHERE application_id=%s", (app,)).fetchone()[0]
    assert name not in prompt and "감정" not in prompt.split("규칙")[1].split("JSON만")[0].replace("감정·표정에 대한 말은 쓰지 않습니다", "")
    bodies = [r[0] for r in conn.execute("SELECT chunk_text FROM chunk_versions WHERE tier IN (1,2) LIMIT 300")]
    for b in bodies:
        for s in re.split(r"[.\n]+", b):
            if len(s.strip()) >= S.get("final.confidential_min_chars"):
                assert s.strip() not in prompt


def test_input_hash_is_stable_for_the_same_records(s0_db_url, conn, finished):
    app = finished()
    with connect(s0_db_url) as c:
        inp = load(c, app)
        algo = {r[0] for r in c.execute("SELECT key FROM algo_type")}
    a = J.build_input(inp, S, run_checks(inp, S), algo, [])
    b = J.build_input(inp, S, run_checks(inp, S), algo, [])
    assert a.input_hash == b.input_hash


def test_bad_format_is_rerequested_once_then_ok(s0_db_url, conn, finished):
    app = finished()
    replies = iter(["이건 JSON이 아님", judge_json()])
    router, ext = s3_router(lambda p: next(replies))
    run_s3(s0_db_url, app, router)
    st, concl, _, _, calls, *_ = report(conn, app)
    assert st == "ok" and calls == 2 and "형식에 맞지 않았습니다" in ext.calls[1]


def test_verify_retry_fixes_a_number_in_the_text(s0_db_url, conn, finished):
    app = finished()
    replies = iter([judge_json(text="점수가 아주 높아 3번 모두 잘했다"), judge_json()])
    router, ext = s3_router(lambda p: next(replies))
    run_s3(s0_db_url, app, router)
    st, _, _, _, calls, *_ = report(conn, app)
    assert st == "ok" and calls == 2 and "숫자·점수·등급" in ext.calls[1]
    assert "점수가 아주" not in json.dumps(conn.execute("SELECT judge FROM final_report WHERE application_id=%s", (app,)).fetchone()[0], ensure_ascii=False)


def test_still_bad_after_retry_drops_the_item_and_conclusion_becomes_null_when_empty(s0_db_url, conn, finished):
    app = finished()
    router, ext = s3_router(lambda p: judge_json(text="점수가 높았다"))                          # 재요청해도 같은 문제
    run_s3(s0_db_url, app, router)
    st, concl, *_ = report(conn, app)
    assert st == "ok" and concl is None                                                       # 강점·약점이 모두 비어 결론 NULL
    assert len(ext.calls) == 2


def test_llm_outage_makes_a_delayed_report_and_selection_stays_open(s0_db_url, conn, finished):
    app = finished()
    router, ext = s3_router(lambda p: (_ for _ in ()).throw(LLMError("down")))
    out = run_s3(s0_db_url, app, router)
    st, concl, *_rest = report(conn, app)
    assert st == "delayed" and concl is None and out["report_status"] == "delayed"
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "report_ready"
    assert conn.execute("SELECT judge IS NULL FROM final_report WHERE application_id=%s", (app,)).fetchone()[0]


def test_auth_error_stops_and_saves_nothing(s0_db_url, conn, finished):
    app = finished()
    router, _ = s3_router(lambda p: (_ for _ in ()).throw(AuthError("401")))
    with pytest.raises(AuthError):
        run_s3(s0_db_url, app, router)
    assert conn.execute("SELECT count(*) FROM final_report WHERE application_id=%s", (app,)).fetchone()[0] == 0
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "interview"


def test_recommend_without_gate_becomes_an_automatic_hold_and_missing_coding_is_flagged(s0_db_url, conn, finished):
    app = finished(totals=(20,))                                                              # 화상 점수가 기준 미만 → gate 미충족
    router, _ = s3_router(lambda p: judge_json())
    run_s3(s0_db_url, app, router)
    st, concl, reason, auto, calls, *_ = report(conn, app)
    assert (concl, auto, calls) == ("hold", True, 1) and "점수 기준 미충족" in reason
    assert "missing:coding" in conn.execute("SELECT flags FROM final_report WHERE application_id=%s", (app,)).fetchone()[0]["flags"]


def test_prompt_tells_the_judge_when_gate_is_not_met(s0_db_url, conn, finished):
    app = finished(totals=(20,))
    router, ext = s3_router(lambda p: judge_json(conclusion="not_recommend", refs_for_conclusion=[{"src": "turn", "id": "3", "quote": None},
                                                                                                    {"src": "turn", "id": "1", "quote": None}]))
    run_s3(s0_db_url, app, router)
    assert "추천 기준 점수를 통과하지 못했거나" in ext.calls[0]


def test_running_again_keeps_one_report(s0_db_url, conn, finished):
    app = finished()
    router, ext = s3_router(lambda p: judge_json())
    first = run_s3(s0_db_url, app, router)
    second = run_s3(s0_db_url, app, router)
    assert first["report_id"] == second["report_id"]
    assert conn.execute("SELECT count(*) FROM final_report WHERE application_id=%s", (app,)).fetchone()[0] == 1


def test_confidential_text_in_the_prompt_stops_before_sending():
    import pytest as _p
    body = "이 문장은 일급 기밀 자료의 내용을 길게 설명하는 문장입니다"
    with _p.raises(J.ConfidentialInPrompt):
        J.assert_no_confidential("앞글 " + body + " 뒷글", [body], S)
    J.assert_no_confidential("전혀 다른 글", [body], S)


def test_excluded_tail_turn_shows_only_score_topic_and_depth():
    t = {"item": 7, "kind": "f2", "topic": "TKT", "band": "상", "depth": 2, "total": 61, "track": "tech"}
    txt = J._fmt_turn(t, tail_ok=False)
    assert "기밀 포함으로 제외" in txt and "61" in txt and "질문:" not in txt and "답변:" not in txt
