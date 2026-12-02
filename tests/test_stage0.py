"""0단계(기반) 검증. 95_build_plan 0단계 완료 기준 중 DB 없이 확인되는 것.
- T-100: tier 1·2 프롬프트를 외부로 보내면 assert
- 설정은 한 곳(settings.yaml)에서, 없는 키는 멈춤
- 실패 처리(10 §11): 재시도 2회, 401·403 즉시 중단, 형식 오류 1회 재요청 후 대체 경로
- 추적(OPEN-C5): tier 1·2 입력·출력 숨김
"""
import os
import re
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from interview_app.config import ROOT, Settings, load_env, load_settings
from interview_app.llm.providers import AnthropicProvider, AuthError, FakeProvider, LLMError, OllamaProvider
from interview_app.llm.router import LLMRouter, RoutingViolation, needs_onprem
from interview_app import tracing

S = load_settings()


def make_router(ext_replies=None, on_replies=None):
    ext = FakeProvider(ext_replies, name="ext", is_onprem=False)
    on = FakeProvider(on_replies, name="on", is_onprem=True)
    return LLMRouter(S, external=ext, onprem=on), ext, on


# ---------- 설정 ----------
def test_settings_values_come_from_yaml():
    assert S.get("interview.branch.deep") == 45
    assert S.get("interview.ce_relevance_min") == 0.4
    assert S.get("llm.retry_on_fail") == 2
    assert S.get("search.rrf_k") == 60


def test_missing_key_stops_instead_of_defaulting():
    with pytest.raises(KeyError):
        S.get("interview.no_such_value")


def test_db_policy_values_are_not_duplicated_in_yaml():
    """hiring_policy·gate_coding_by_grade 값은 DB에만 둔다 (주석 제외 본문에 키가 없어야 함)."""
    import yaml
    data = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    flat = str(data)
    for k in ("invite_days", "hold_days", "gate_tech", "fill_score_min", "preliminary_top"):
        assert k not in flat


def test_load_env_reports_key_names_only(tmp_path):
    f = tmp_path / ".env"
    f.write_text("﻿FOO_TEST_KEY=secret-value\n# c\nBAR=1\n", encoding="utf-8")
    os.environ.pop("FOO_TEST_KEY", None)
    keys = load_env(f)
    assert keys == ["FOO_TEST_KEY", "BAR"] and os.environ["FOO_TEST_KEY"] == "secret-value"
    os.environ.pop("FOO_TEST_KEY"); os.environ.pop("BAR", None)


# ---------- T-100 라우팅 ----------
@pytest.mark.parametrize("tiers,onprem", [((1,), True), ((2,), True), ((3, 1), True), ((0, 3), False),
                                          ((3,), False), ((0,), False), ((), False)])
def test_needs_onprem_is_tier_in_1_2(tiers, onprem):
    assert needs_onprem(tiers) is onprem


def test_tier4_is_rejected():
    with pytest.raises(RoutingViolation):
        needs_onprem((4,))


@pytest.mark.parametrize("tiers", [(1,), (2,), (3, 2), (0, 1)])
def test_tier_1_2_never_reach_external(tiers):
    r, ext, on = make_router(on_replies=["{}"])
    r.call("p", tiers, node="gen")
    assert ext.calls == [] and len(on.calls) == 1
    assert r.audit[-1].route == "onprem" and r.audit[-1].min_tier == min(tiers)


def test_tier_3_and_0_go_external():
    r, ext, on = make_router(ext_replies=["{}"])
    r.call("p", (3, 0), node="gen")
    assert len(ext.calls) == 1 and on.calls == []


def test_no_consent_forces_onprem():
    r, ext, on = make_router()
    r.call("p", (3,), node="gen", consent_overseas=False)
    assert ext.calls == [] and len(on.calls) == 1


def test_misconfigured_providers_are_refused_at_construction():
    with pytest.raises(AssertionError):
        LLMRouter(S, external=FakeProvider(is_onprem=True), onprem=FakeProvider(is_onprem=True))
    with pytest.raises(AssertionError):
        LLMRouter(S, external=FakeProvider(is_onprem=False), onprem=FakeProvider(is_onprem=False))


def test_banned_word_blocks_external_send_but_not_onprem():
    r, ext, on = make_router(ext_replies=["{}"], on_replies=["{}"])
    with pytest.raises(RoutingViolation):
        r.call("본문 INTERNAL-코드명 포함", (3,), node="gen", banned_words=["INTERNAL-코드명"])
    assert ext.calls == []
    r.call("본문 INTERNAL-코드명 포함", (2,), node="gen", banned_words=["INTERNAL-코드명"])   # 온프레미스는 허용
    assert len(on.calls) == 1


# ---------- 실패 처리 ----------
def test_retry_twice_then_succeed():
    r, ext, _ = make_router(ext_replies=[LLMError("x"), LLMError("x"), "{}"])
    assert r.call("p", (3,), node="n") == "{}"
    assert len(ext.calls) == 3 and r.audit[-1].attempts == 3 and r.audit[-1].ok


def test_gives_up_after_retries():
    r, ext, _ = make_router(ext_replies=[LLMError("x")])
    with pytest.raises(LLMError):
        r.call("p", (3,), node="n")
    assert len(ext.calls) == 3 and not r.audit[-1].ok


@pytest.mark.parametrize("fail", [AuthError("401"), AuthError("403")])
def test_auth_error_stops_without_retry(fail):
    r, ext, _ = make_router(ext_replies=[fail, "{}"])
    with pytest.raises(AuthError):
        r.call("p", (3,), node="n")
    assert len(ext.calls) == 1


class Out(BaseModel):
    answer: str


def test_structured_ok():
    r, *_ = make_router(ext_replies=['앞말 {"answer": "예"} 뒷말'])
    res = r.call_structured("p", Out, (3,), node="n", fallback=None)
    assert res.value == Out(answer="예") and not res.used_fallback and res.flags == []


def test_structured_rerequests_once_then_ok():
    r, ext, _ = make_router(ext_replies=["깨진 출력", '{"answer": "예"}'])
    res = r.call_structured("p", Out, (3,), node="n", fallback=None)
    assert res.value == Out(answer="예") and len(ext.calls) == 2 and res.flags == ["n:bad_format_1"]


def test_structured_falls_back_after_second_bad_format():
    r, ext, _ = make_router(ext_replies=['{"wrong": 1}'])
    res = r.call_structured("p", Out, (3,), node="n", fallback="대체")
    assert res.value == "대체" and res.used_fallback and len(ext.calls) == 2
    assert res.flags[-1] == "n:fallback"


def test_structured_llm_failure_goes_to_fallback_not_exception():
    r, *_ = make_router(ext_replies=[LLMError("x")])
    res = r.call_structured("p", Out, (3,), node="n", fallback="대체")
    assert res.value == "대체" and res.flags == ["n:llm_failed"]


def test_structured_auth_error_still_stops():
    r, *_ = make_router(ext_replies=[AuthError("401")])
    with pytest.raises(AuthError):
        r.call_structured("p", Out, (3,), node="n", fallback="대체")


# ---------- 제공자 (HTTP는 가짜 transport) ----------
def test_anthropic_maps_401_to_auth_error(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k"); monkeypatch.setenv("ANTHROPIC_MODEL", "m")
    p = AnthropicProvider(client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(401))))
    with pytest.raises(AuthError):
        p.chat("hi")


def test_anthropic_parses_text_and_never_leaks_key_in_errors(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret"); monkeypatch.setenv("ANTHROPIC_MODEL", "m")
    ok = AnthropicProvider(client=httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"content": [{"type": "text", "text": "안녕"}]}))))
    assert ok.chat("hi") == "안녕"
    bad = AnthropicProvider(client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500))))
    with pytest.raises(LLMError) as e:
        bad.chat("hi")
    assert "sk-secret" not in str(e.value)


def test_ollama_parses_reply_and_turns_off_thinking_for_qwen3():
    seen = {}

    def handler(req):
        import json
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"message": {"content": '{"a":1}'}})

    p = OllamaProvider("qwen3.5:4b", host="http://x", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert p.chat("hi") == '{"a":1}' and seen["think"] is False and p.is_onprem


# ---------- 추적 ----------
def test_trace_tags_use_configured_names():
    assert tracing.tags(S, application_id="A1", phase="S2", q_index=3, other="x") == [
        "application_id:A1", "phase:S2", "q_index:3"]
    assert tracing.tags(S, application_id="A1") == ["application_id:A1"]


def test_trace_hides_tier_1_2_and_tokens():
    assert tracing.allow_io(S, (0, 3)) and not tracing.allow_io(S, (3, 2)) and not tracing.allow_io(S, (1,))
    assert tracing.scrub(S, {"q": "기밀"}, (2,)) == {"hidden": "tier 1·2 내용 포함"}
    assert tracing.scrub(S, {"invite_token": "t", "q": "ok"}, (3,)) == {"invite_token": "[hidden]", "q": "ok"}


# ---------- 코드에 숫자를 적지 않는다 ----------
def test_no_threshold_literals_in_app_code():
    """분기·재시도 기준 숫자(70·40·0.4·0.3·0.6)가 앱 코드에 직접 적혀 있지 않다."""
    pat = re.compile(r"(?<![\w.])(?:70|40|0\.4|0\.3|0\.6)(?![\w.])")
    offenders = []
    for f in (ROOT / "interview_app").rglob("*.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if pat.search(code):
                offenders.append(f"{f.name}:{n}")
    assert offenders == []
