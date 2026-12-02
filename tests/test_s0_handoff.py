"""S0 handoff (DB 0032) · 결핍 가치 계산. 실제 DB·가짜 LLM·가짜 임베더. S0_TEST_URL 필요."""
import hashlib
import json
import re

import numpy as np
import psycopg
import pytest

from interview_app.config import load_settings
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s0.decide import save_decision
from interview_app.s0.handoff import VALUES, handoff_node, zscores
from interview_app.s0.schemas import HrDecision
from conftest import needs_db

S = load_settings()


class FakeEmbedder:
    """글자 2-gram 해시 벡터(64차원, 정규화). 의미는 없지만 같은 글자가 많으면 가깝다."""
    name = "fake-bigram"

    def __call__(self, texts):
        out = []
        for t in texts:
            v = np.zeros(64, dtype="float32")
            t = re.sub(r"\s+", "", t)
            for i in range(len(t) - 1):
                v[int(hashlib.md5(t[i:i + 2].encode()).hexdigest(), 16) % 64] += 1
            out.append((v / (np.linalg.norm(v) or 1)).tolist())
        return out


def resume_sentences(prompt):
    body = prompt.split("[이력서 원문]", 1)[1].split("규칙", 1)[0]
    return [m.strip() for m in re.findall(r"- 담당역할: (.+)", body) if len(m.strip()) >= 8]


def make_reply(*, hyde="이 사람은 중복 요청 문제를 재현해 팀에 공유했다.", cite=False, fabricate=False):
    def reply(prompt):
        if "검색용 가상 문서" in prompt:
            return json.dumps({"hyde_doc": hyde}) if hyde is not None else "형식이 아님"
        vals = re.findall(r"^- ([A-Z]{3}): ", prompt, re.M)
        quote = "이력서 어디에도 없는 지어낸 문장입니다." if fabricate else (resume_sentences(prompt) or [""])[0]
        return json.dumps({"values": [{"value": v, "indicator": "x", "quote": quote if cite else ""} for v in vals]})
    return reply


def router_for(reply):
    ext = FakeProvider(reply, name="ext", model="fake-ext", is_onprem=False)
    on = FakeProvider(lambda p: "{}", name="on", model="fake-on", is_onprem=True)
    return LLMRouter(S, external=ext, onprem=on), ext, on


def passed_app(conn, new_app, base="T01_kim"):
    app = new_app(base)
    r = save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인"))
    assert r.flag is None
    return app


def row(conn, app):
    return conn.execute("""SELECT weak_value, weak_basis, hyde_doc, is_synthetic, flags, coverage, check_in_list
                           FROM handoff WHERE application_id=%s""", (app,)).fetchone()


def status(conn, app):
    return conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0]


# ── z 점수 (DB 없음) ────────────────────────────────────────
def test_zscores_without_population_is_raw_coverage():
    cov = {v: 0.1 * (i + 1) for i, v in enumerate(VALUES)}
    assert zscores(cov, []) == cov


def test_zscores_corrects_per_value_baseline():
    cov = {v: 0.5 for v in VALUES}
    others = [{v: 0.5 if v != "COL" else 0.9 for v in VALUES}, {v: 0.5 if v != "COL" else 0.7 for v in VALUES}]
    z = zscores(cov, others)
    assert z["COL"] < 0 and z["OWN"] == 0          # 원래 높게 나오는 가치는 같은 값이어도 낮게 보정된다


needs = needs_db


@needs
def test_handoff_before_pass_is_refused_and_leaves_nothing(conn, new_app):
    app = new_app()
    res = handoff_node(conn, router_for(make_reply())[0], FakeEmbedder(), app)
    assert res["flags"] == ["handoff:HANDOFF_BEFORE_PASS"] and res["weak_value"] is None
    assert row(conn, app) is None and status(conn, app) == "submitted"


@needs
def test_no_citation_makes_that_value_the_weak_value_and_moves_status(conn, new_app):
    app = passed_app(conn, new_app)
    res = handoff_node(conn, router_for(make_reply(cite=False))[0], FakeEmbedder(), app)
    assert res["weak_basis"] == "no_citation" and res["weak_value"] in VALUES and res["flags"] == []
    weak, basis, hyde, synth, flags, cov, _ = row(conn, app)
    assert (weak, basis, synth) == (res["weak_value"], "no_citation", True) and hyde
    assert set(cov) == set(VALUES) and status(conn, app) == "coding_waiting"


@needs
def test_all_cited_falls_back_to_lowest_coverage(conn, new_app):
    app = passed_app(conn, new_app, "T02_lee")
    res = handoff_node(conn, router_for(make_reply(cite=True))[0], FakeEmbedder(), app)
    assert res["weak_basis"] == "lowest_coverage" and res["weak_value"] in VALUES


@needs
def test_fabricated_quote_does_not_count_as_a_citation(conn, new_app):
    app = passed_app(conn, new_app)
    res = handoff_node(conn, router_for(make_reply(cite=True, fabricate=True))[0], FakeEmbedder(), app)
    assert res["weak_basis"] == "no_citation"


@needs
def test_hyde_failure_continues_without_it(conn, new_app):
    app = passed_app(conn, new_app)
    res = handoff_node(conn, router_for(make_reply(hyde=None))[0], FakeEmbedder(), app)
    assert "hyde_failed" in res["flags"] and res["weak_value"] in VALUES
    assert row(conn, app)[2] is None


@needs
def test_value_quote_failure_saves_without_weak_value(conn, new_app):
    app = passed_app(conn, new_app)

    def reply(prompt):
        if "검색용 가상 문서" in prompt:
            return json.dumps({"hyde_doc": "이 사람은 문제를 공유했다."})
        raise LLMError("down")

    res = handoff_node(conn, router_for(reply)[0], FakeEmbedder(), app)
    assert res["weak_value"] is None and "value_quote_failed" in res["flags"]
    assert row(conn, app)[0] is None and status(conn, app) == "coding_waiting"   # 결핍 가치 없이 저장하고 진행


@needs
def test_embedder_failure_saves_without_weak_value(conn, new_app):
    app = passed_app(conn, new_app)

    def boom(texts):
        raise RuntimeError("out of memory")

    res = handoff_node(conn, router_for(make_reply())[0], boom, app)
    assert res["weak_value"] is None and any(f.startswith("embed_failed") for f in res["flags"])
    assert status(conn, app) == "coding_waiting"


@needs
def test_auth_error_stops(conn, new_app):
    app = passed_app(conn, new_app)
    with pytest.raises(AuthError):
        handoff_node(conn, router_for(lambda p: (_ for _ in ()).throw(AuthError("401")))[0], FakeEmbedder(), app)
    assert row(conn, app) is None and status(conn, app) == "screen_passed"


@needs
def test_rerun_overwrites_the_same_row(conn, new_app):
    app = passed_app(conn, new_app)
    r = router_for(make_reply())[0]
    handoff_node(conn, r, FakeEmbedder(), app)
    handoff_node(conn, r, FakeEmbedder(), app)
    assert conn.execute("SELECT count(*) FROM handoff WHERE application_id=%s", (app,)).fetchone()[0] == 1
    assert status(conn, app) == "coding_waiting"


@needs
def test_external_prompts_contain_no_applicant_name_or_contact(conn, new_app):
    app = passed_app(conn, new_app)
    name, phone = conn.execute("SELECT name, phone FROM candidate_pii p JOIN applications a USING (candidate_id) WHERE application_id=%s",
                               (app,)).fetchone()
    router, ext, on = router_for(make_reply())
    handoff_node(conn, router, FakeEmbedder(), app)
    assert ext.calls and all(name not in c and phone not in c for c in ext.calls) and on.calls == []


@needs
def test_no_consent_uses_onprem_only(conn, new_app):
    app = passed_app(conn, new_app)
    router, ext, on = router_for(make_reply())
    on._replies = make_reply()
    handoff_node(conn, router, FakeEmbedder(), app, consent_overseas=False)
    assert ext.calls == [] and on.calls


# ── DB 제약 ────────────────────────────────────────────────
@needs
@pytest.mark.parametrize("cols,vals", [("weak_value", "'OWN'"),                                  # 근거 없이 가치만
                                       ("weak_basis", "'no_citation'"),                           # 가치 없이 근거만
                                       ("weak_value, weak_basis", "'ZZZ','no_citation'"),         # 모르는 가치
                                       ("is_synthetic", "false")])                                # HyDE 표시는 항상 true
def test_handoff_table_constraints(conn, new_app, cols, vals):
    app = passed_app(conn, new_app)
    with pytest.raises(psycopg.errors.Error):
        conn.execute(f"INSERT INTO handoff (application_id, {cols}) VALUES (%s, {vals})", (app,))


@needs
def test_handoff_key_cannot_change(conn, new_app):
    a, b = passed_app(conn, new_app), passed_app(conn, new_app, "T02_lee")
    handoff_node(conn, router_for(make_reply())[0], FakeEmbedder(), a)
    with pytest.raises(psycopg.errors.Error):
        conn.execute("UPDATE handoff SET application_id=%s WHERE application_id=%s", (b, a))
