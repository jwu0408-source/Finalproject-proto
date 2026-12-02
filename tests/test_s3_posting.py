"""S3 공고 단위 thread: 이진 삽입 순위 · 확정 패스 · ⏸ hr_decide · save_final_decision · 보류 만료. 실제 DB + 가짜 LLM. S0_TEST_URL 필요."""
import json
import math
import re
import time

import pytest

from interview_app.config import load_settings
from interview_app.db import connect
from interview_app.graph.checkpoint import open_checkpointer
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s3 import rank as R
from interview_app.s3.posting import GraphVersionMismatch, build_posting_graph, resume, start, waiting
from conftest import needs_db
from test_s3_graph import GATE_OK, ANS, finished, judge_json, run_s3, s3_router  # noqa: F401  (finished 고정물 재사용)
from test_s2_graph import interview_app  # noqa: F401

pytestmark = needs_db
S = load_settings()
GV = S.get("final.posting_graph_version")


@pytest.fixture
def posting(conn):
    code = f"JP-X{time.time_ns() % 10**9}"
    conn.execute("CREATE TEMP TABLE _p AS SELECT * FROM job_postings WHERE posting_code='JP-BE-01'")
    conn.execute("UPDATE _p SET posting_code=%s, closed_at=NULL, closed_by=NULL, close_reason=NULL, close_at=NULL", (code,))
    conn.execute("INSERT INTO job_postings SELECT * FROM _p")
    conn.execute("DROP TABLE _p")
    return code


def close(conn, code):
    conn.execute("UPDATE job_postings SET closed_at = now() - interval '1 minute', closed_by='담당관A' WHERE posting_code=%s", (code,))


def pair_reply(pick_a=None, reason="점수 칸과 총평 칸을 비교했다. 더 근거가 탄탄한 쪽을 골랐다.", refs=None, calls=None):
    """프롬프트의 화상 기술 점수가 높은 쪽을 고르는 가짜 rank_agent. pick_a가 있으면 항상 그 쪽(위치 편향 흉내)."""
    def f(prompt):
        if calls is not None:
            calls.append(prompt)
        sa = float(re.search(r"## 지원자 A\n.*?화상 기술 점수: ([\d.]+)", prompt, re.S).group(1))
        sb = float(re.search(r"## 지원자 B\n.*?화상 기술 점수: ([\d.]+)", prompt, re.S).group(1))
        w = pick_a if pick_a else ("A" if sa >= sb else "B")
        return json.dumps({"winner": w, "reason": reason,
                           "refs": refs or [{"side": "A", "section": "scores", "ord": 1}, {"side": "B", "section": "scores", "ord": 1}]}, ensure_ascii=False)
    return f


def make_reports(conn, url, finished, posting, monkeypatch, totals):
    monkeypatch.setattr("interview_app.s3.load._gate", lambda *a, **k: GATE_OK)
    apps = []
    for t in totals:
        app = finished(totals=(t,), posting=posting)
        router, _ = s3_router(lambda p: judge_json())
        run_s3(url, app, router)
        apps.append(app)
    assert all(conn.execute("SELECT conclusion FROM final_report WHERE application_id=%s", (a,)).fetchone()[0] == "recommend" for a in apps)
    return apps


def rank_router(reply):
    ext = FakeProvider(reply, name="anthropic", model="fake-rank", is_onprem=False)
    on = FakeProvider(lambda p: "{}", name="ollama", model="fake-on", is_onprem=True)
    return LLMRouter(S, external=ext, onprem=on), ext


def graph(url, saver, router):
    return build_posting_graph(S, connect=lambda: connect(url), router=router, checkpointer=saver)


def table(conn, posting):
    return conn.execute("SELECT application_id, source FROM v_llm_ranking_latest WHERE posting_code=%s ORDER BY position", (posting,)).fetchall()


def decide(report_id, decision="pass", **kw):
    return {"phase": "S3", "graph_version": GV, "decision": decision, "decided_by": "담당관A", "reason": "사유", "report_id": str(report_id), **kw}


def report_id(conn, app):
    return conn.execute("SELECT report_id FROM final_report WHERE application_id=%s", (app,)).fetchone()[0]


def test_insertion_orders_by_the_llm_and_records_every_comparison(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 95, 60, 88))        # 도착 순서 ≠ 점수 순서
    router, ext = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        out = start(graph(s0_db_url, saver, router), S, posting)
    by_score = [apps[1], apps[3], apps[0], apps[2]]
    assert [a for a, _ in table(conn, posting)] == by_score and {s for _, s in table(conn, posting)} == {"llm"}
    runs = conn.execute("SELECT version, phase, application_id, comparisons FROM llm_ranking_run WHERE posting_code=%s ORDER BY version", (posting,)).fetchall()
    assert [r[2] for r in runs] == apps and all(r[1] == "insert" for r in runs)                    # 도착(보고서) 순서대로 하나씩
    for (v, _, _, comps), n in zip(runs, range(0, 4)):
        assert comps <= (math.ceil(math.log2(n + 1)) if n else 0)                                  # 삽입당 비교 ≤ ⌈log₂(n+1)⌉
    rows = conn.execute("SELECT asked_order, winner, phase, jsonb_array_length(refs), provider, prompt_version FROM rank_comparison WHERE posting_code=%s", (posting,)).fetchall()
    assert rows and {r[0] for r in rows} == {"ab", "ba"} and all(r[1] in ("a", "b") and r[2] == "insert" and r[3] == 2 for r in rows)
    assert len(rows) == 2 * sum(r[3] for r in runs)                                                # 비교 1회 = 호출 2회
    assert all(r[4] == "anthropic" and r[5] == "rank_v1" for r in rows)
    assert out["ready"] is False and out["pending"] == 0                                           # 공고가 열려 있어 ⏸ 없이 끝남
    assert not conn.execute("SELECT rank_final FROM v_posting_eval_status WHERE posting_code=%s", (posting,)).fetchone()[0]


def test_rank_prompt_has_only_the_two_reports_no_names_no_answers_and_no_emotion(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 90))
    calls = []
    router, ext = rank_router(pair_reply(calls=calls))
    with open_checkpointer(s0_db_url) as saver:
        start(graph(s0_db_url, saver, router), S, posting)
    assert len(calls) == 2
    names = [r[0] for r in conn.execute("SELECT name FROM candidate_pii p JOIN applications a USING (candidate_id) WHERE a.posting_code=%s", (posting,))]
    for p in calls:
        assert not any(n in p for n in names) and ANS[:25] not in p and "감정" not in p.split("## 지원자 A")[1]
        assert "지원자 A" in p and "지원자 B" in p and "화상 기술 점수" in p
    assert calls[0] != calls[1]                                                                    # (A,B)·(B,A) 순서가 바뀜


def test_closed_posting_gets_a_finalize_pass_then_waits_for_the_human(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 95, 60))
    close(conn, posting)
    router, ext = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        out = start(g, S, posting)
        assert out["ready"] is True and out["open_reports"] == 3 and waiting(g, S, posting)
        assert start(g, S, posting) is None                                                        # ⏸에서 기다리는 중이면 다시 돌지 않는다
    fin = conn.execute("SELECT version, phase, application_id, comparisons FROM llm_ranking_run WHERE posting_code=%s ORDER BY version DESC LIMIT 1", (posting,)).fetchone()
    assert fin[1] == "finalize" and fin[2] is None and fin[3] == 2                                 # 3명 → 인접 쌍 2회
    st = conn.execute("SELECT complete, rank_final, closed FROM v_posting_eval_status WHERE posting_code=%s", (posting,)).fetchone()
    assert st == (True, True, True)
    assert conn.execute("SELECT count(*) FROM rank_comparison WHERE posting_code=%s AND phase='finalize'", (posting,)).fetchone()[0] == 4


def test_finalize_swaps_when_the_second_look_disagrees(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (95, 80))
    state = {"finalize": False}
    base = pair_reply()

    def reply(prompt):
        if state["finalize"]:                                   # 확정 패스에서는 점수가 낮은 쪽을 이긴 것으로 (뒤집힘)
            return pair_reply(pick_a="A" if float(re.search(r"## 지원자 A\n.*?화상 기술 점수: ([\d.]+)", prompt, re.S).group(1)) <
                              float(re.search(r"## 지원자 B\n.*?화상 기술 점수: ([\d.]+)", prompt, re.S).group(1)) else "B")(prompt)
        return base(prompt)

    router, _ = rank_router(reply)
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        start(g, S, posting)                                    # 열려 있음: 삽입만
        assert [a for a, _ in table(conn, posting)] == apps
        close(conn, posting)
        state["finalize"] = True
        start(g, S, posting)
    assert [a for a, _ in table(conn, posting)] == [apps[1], apps[0]]                              # 자리가 바뀜
    assert conn.execute("SELECT phase FROM llm_ranking_run WHERE posting_code=%s ORDER BY version DESC LIMIT 1", (posting,)).fetchone()[0] == "finalize"


def test_position_bias_disagreement_is_a_tie_and_falls_back_to_score_order(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (70, 90))
    router, _ = rank_router(pair_reply(pick_a="A"))             # 항상 먼저 보인 쪽 → (A,B)·(B,A)가 엇갈림
    with open_checkpointer(s0_db_url) as saver:
        start(graph(s0_db_url, saver, router), S, posting)
    assert table(conn, posting) == [(apps[1], "llm"), (apps[0], "llm")]                            # 동급 → 점수 순(90이 위)
    w = conn.execute("SELECT asked_order, winner FROM rank_comparison WHERE posting_code=%s ORDER BY comparison_id", (posting,)).fetchall()
    assert [x[0] for x in w] == ["ab", "ba"] and w[0][1] != w[1][1]


def test_failed_comparison_places_the_applicant_by_score_with_score_fallback(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (70, 90))
    first = {"n": 0}

    def reply(p):
        raise LLMError("down")

    router, _ = rank_router(reply)
    with open_checkpointer(s0_db_url) as saver:
        out = start(graph(s0_db_url, saver, router), S, posting)                                   # 두 번째 지원자의 비교가 실패
    t = table(conn, posting)
    assert [a for a, _ in t] == [apps[1], apps[0]] and dict(t)[apps[1]] == "score_fallback" and dict(t)[apps[0]] == "llm"
    f = conn.execute("SELECT winner, fail_reason FROM rank_comparison WHERE posting_code=%s", (posting,)).fetchall()
    assert f and all(w is None and r.startswith("llm_failed") for w, r in f)
    assert any("score_fallback" in x for x in out["flags"])


def test_bad_output_is_retried_once_then_ok_and_a_broken_one_fails_the_comparison(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (70, 90))
    good, seq = pair_reply(), {"i": 0}

    def reply(p):
        seq["i"] += 1
        if seq["i"] == 1:                                                  # 첫 방향의 첫 답: 없는 칸을 가리킴
            return pair_reply(refs=[{"side": "A", "section": "nontech", "ord": 9}])(p)
        return good(p)

    router, ext = rank_router(reply)
    with open_checkpointer(s0_db_url) as saver:
        start(graph(s0_db_url, saver, router), S, posting)
    rows = conn.execute("SELECT attempt, winner, fail_reason FROM rank_comparison WHERE posting_code=%s ORDER BY comparison_id", (posting,)).fetchall()
    assert rows[0][0] == 1 and rows[0][1] is None and "refs" in rows[0][2] and rows[1][0] == 2 and rows[1][1] in ("a", "b")
    assert "이전 출력의 문제" in ext.calls[1]
    assert table(conn, posting)[0][0] == apps[1]


@pytest.mark.parametrize("reason", ["거짓 없이 진실한 답이었다.", "첫째 문장이다. 둘째 문장이다. 셋째 문장이다."])
def test_reason_with_banned_words_or_too_long_is_rejected(s0_db_url, conn, finished, posting, monkeypatch, reason):
    make_reports(conn, s0_db_url, finished, posting, monkeypatch, (70, 90))
    router, _ = rank_router(pair_reply(reason=reason))
    with open_checkpointer(s0_db_url) as saver:
        out = start(graph(s0_db_url, saver, router), S, posting)
    rows = conn.execute("SELECT winner, attempt FROM rank_comparison WHERE posting_code=%s", (posting,)).fetchall()
    assert rows and all(w is None for w, _ in rows) and {a for _, a in rows} == {1, 2}              # 재요청해도 같아 → 그 비교는 점수 순
    assert any("score_fallback" in x for x in out["flags"])


def test_auth_error_stops_the_ranking_and_leaves_the_queue(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (70, 90))
    n = {"i": 0}

    def reply(p):
        n["i"] += 1
        if n["i"] > 0:
            raise AuthError("401")

    router, _ = rank_router(reply)
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        with pytest.raises(AuthError):
            start(g, S, posting)
    assert [a for a, _ in table(conn, posting)] == [apps[0]]                                       # 첫 지원자는 비교 상대가 없어 들어갔고 둘째는 대기로 남음
    assert R.pending(conn, posting) == [apps[1]]


def test_human_decisions_move_status_and_the_thread_ends_after_the_last(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 95, 60))
    close(conn, posting)
    router, _ = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        start(g, S, posting)
        top, mid, last = [a for a, _ in table(conn, posting)]
        out = resume(g, S, posting, decide(report_id(conn, top), "pass"))
        assert out["open_reports"] == 2 and waiting(g, S, posting)
        out = resume(g, S, posting, decide(report_id(conn, mid), "reject"))
        assert out["open_reports"] == 1
        out = resume(g, S, posting, decide(report_id(conn, last), "hold"))                         # 보류: 상태 유지, 계속 대기
        assert out["open_reports"] == 1 and waiting(g, S, posting)
    st = dict(conn.execute("SELECT application_id, status FROM applications WHERE application_id = ANY(%s)", (apps,)).fetchall())
    assert (st[top], st[mid], st[last]) == ("final_pass", "final_fail", "report_ready")
    d = conn.execute("""SELECT decision, decided_by, report_id, rank_at_decision, preliminary_at_decision, interview_session_id IS NOT NULL
                        FROM final_decisions WHERE application_id=%s""", (top,)).fetchone()
    assert d == ("pass", "담당관A", report_id(conn, top), 1, True, True)                            # 결정 당시 순위 사본


def test_wrong_phase_version_report_or_system_decider_is_ignored_and_flagged(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 95))
    close(conn, posting)
    router, _ = rank_router(pair_reply())
    other = f"{posting}-no"
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        start(g, S, posting)
        rid = report_id(conn, apps[0])
        for bad, flag in ((decide(rid, phase="HR1"), "ignored_resume(phase=HR1)"),
                          (decide(rid, graph_version="old"), "ignored_resume(graph_version=old)"),
                          (decide(rid, "pass", decided_by="system:hold_expired"), "ignored_resume(phase=S3)"),
                          (decide(99999999, "pass"), "DECISION_STALE_REPORT")):
            out = resume(g, S, posting, bad)
            assert any(flag in f for f in out["flags"]), (bad, out["flags"])
            assert waiting(g, S, posting)
    assert conn.execute("SELECT count(*) FROM final_decisions WHERE application_id = ANY(%s)", (apps,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM applications WHERE application_id = ANY(%s) AND status='report_ready'", (apps,)).fetchone()[0] == 2


def test_graph_version_is_checked_on_resume(s0_db_url, conn, finished, posting, monkeypatch):
    make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80,))
    close(conn, posting)
    router, _ = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        start(g, S, posting)
        S._data["final"]["posting_graph_version"] = "s3p-next"
        try:
            with pytest.raises(GraphVersionMismatch):
                resume(g, S, posting, decide(1, "pass"))
        finally:
            S._data["final"]["posting_graph_version"] = GV


def test_decisions_are_refused_by_the_db_before_the_posting_is_closed_and_ranked(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80,))
    router, _ = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        start(g, S, posting)                                          # 열려 있음 → ⏸ 없음
        from interview_app.s3.decide import HrDecideResume, save_final_decision
        res = save_final_decision(conn, posting, HrDecideResume(**decide(report_id(conn, apps[0]), "pass")))
        assert res.flag == "POSTING_EVAL_INCOMPLETE"
        close(conn, posting)
        res = save_final_decision(conn, posting, HrDecideResume(**decide(report_id(conn, apps[0]), "pass")))
        assert res.flag == "POSTING_RANK_NOT_FINAL"                   # 마감은 됐지만 확정 패스 전
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (apps[0],)).fetchone()[0] == "report_ready"


def test_hold_expiry_is_refused_before_and_accepted_after_the_deadline(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 95))
    close(conn, posting)
    router, _ = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        start(g, S, posting)
        top, second = [a for a, _ in table(conn, posting)]
        resume(g, S, posting, decide(report_id(conn, second), "hold"))
        sig = {"phase": "S3", "graph_version": GV, "hold_expired": True, "application_id": second}
        out = resume(g, S, posting, sig)
        assert any("HOLD_NOT_EXPIRED" in f for f in out["flags"]) and waiting(g, S, posting)
        conn.execute("UPDATE hiring_policy SET hold_days=0")                                       # 기간은 DB 한 곳. 테스트에서만 0
        try:
            out = resume(g, S, posting, sig)
        finally:
            conn.execute("UPDATE hiring_policy SET hold_days=3")
        assert out["open_reports"] == 1 and out["hr_outcome"] == "reject"
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (second,)).fetchone()[0] == "final_fail"
    assert conn.execute("SELECT decision, decided_by FROM final_decisions WHERE application_id=%s ORDER BY decision_id DESC LIMIT 1", (second,)).fetchone() == ("reject", "system:hold_expired")
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (top,)).fetchone()[0] == "report_ready"


def test_running_again_does_not_duplicate_ranking_rows(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (80, 95))
    router, ext = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, router)
        start(g, S, posting)
        n = len(ext.calls)
        start(g, S, posting)
    assert len(ext.calls) == n and len(table(conn, posting)) == 2
    assert conn.execute("SELECT count(*) FROM llm_ranking_run WHERE posting_code=%s", (posting,)).fetchone()[0] == 2


def test_batch_max_limits_how_many_are_ranked_per_call_and_the_next_call_continues(s0_db_url, conn, finished, posting, monkeypatch):
    apps = make_reports(conn, s0_db_url, finished, posting, monkeypatch, (70, 80, 90))
    router, _ = rank_router(pair_reply())
    old = S._data["final"]["rank"]["batch_max"]
    S._data["final"]["rank"]["batch_max"] = 2
    try:
        with open_checkpointer(s0_db_url) as saver:
            g = graph(s0_db_url, saver, router)
            out = start(g, S, posting)
            assert out["pending"] == 1 and len(table(conn, posting)) == 2
            out = start(g, S, posting)
            assert out["pending"] == 0 and len(table(conn, posting)) == 3
    finally:
        S._data["final"]["rank"]["batch_max"] = old


def test_no_recommend_means_no_ranking_and_decisions_are_open_after_close(s0_db_url, conn, finished, posting, monkeypatch):
    """recommend가 없는 공고는 순위 확정 조건이 없다(posting_rank_final = true) — 그래도 마감되면 ⏸까지 간다."""
    monkeypatch.setattr("interview_app.s3.load._gate", lambda *a, **k: GATE_OK)
    app = finished(totals=(80,), posting=posting)
    router, _ = s3_router(lambda p: judge_json(conclusion="not_recommend"))
    run_s3(s0_db_url, app, router)
    close(conn, posting)
    rr, ext = rank_router(pair_reply())
    with open_checkpointer(s0_db_url) as saver:
        g = graph(s0_db_url, saver, rr)
        out = start(g, S, posting)
        assert out["ready"] is True and waiting(g, S, posting) and not ext.calls
        resume(g, S, posting, decide(report_id(conn, app), "reject"))
    assert conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] == "final_fail"
    assert conn.execute("SELECT count(*) FROM llm_ranking_run WHERE posting_code=%s", (posting,)).fetchone()[0] == 0
