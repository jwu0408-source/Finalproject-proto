"""S2 LLM 어댑터: 라우팅·재요청·추적. DB 없음."""
import json

import pytest

from interview_app.config import load_settings
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter, RoutingViolation
from interview_app.s2.llm import LabRouter

S = load_settings()
Q = lambda x: None if isinstance(x.get("question"), str) and len(x["question"]) >= 5 else "question 없음"   # noqa: E731


def make(ext_reply, on_reply=None, consent=True):
    ext = FakeProvider(ext_reply, name="ext", model="fake-ext", is_onprem=False)
    on = FakeProvider(on_reply or (lambda p: json.dumps({"question": "온프레미스 질문입니다 어떻게 하시겠어요?"})), name="on", model="fake-on", is_onprem=True)
    return LabRouter(S, LLMRouter(S, external=ext, onprem=on), consent_api=consent, thread="t1"), ext, on


FILL = dict(reason="r", method="m", question="이전 질문", answer="답", qtype="experience", evidence="(없음)")


def test_tier_3_goes_external_and_tier_1_2_stay_onprem():
    lr, ext, on = make(lambda p: json.dumps({"question": "외부 질문입니다 어떻게 하시겠어요?"}))
    d, rec = lr.call("tech_retry", 3, "gen:retry", validate=Q, **FILL)
    assert d["question"].startswith("외부") and rec["provider"] == "ext" and len(ext.calls) == 1 and on.calls == []
    for tier in (1, 2):
        d, rec = lr.call("tech_retry", tier, "gen:f2", validate=Q, **FILL)
        assert rec["provider"] == "on"
    assert len(ext.calls) == 1                                                  # tier 1·2는 외부로 가지 않음


def test_no_consent_forces_onprem_for_everything():
    lr, ext, on = make(lambda p: "{}", consent=False)
    lr.call("tech_retry", 3, "gen:retry", validate=Q, **FILL)
    assert ext.calls == [] and len(on.calls) >= 1


def test_invalid_output_is_rerequested_once_with_the_reason():
    replies = iter(["이건 JSON이 아님", json.dumps({"question": "두 번째 답은 올바른 질문입니다 어떻게 하시겠어요?"})])
    lr, ext, _ = make(lambda p: next(replies))
    d, rec = lr.call("tech_retry", 3, "gen:retry", validate=Q, **FILL)
    assert d and rec["attempt"] == 2 and len(ext.calls) == 2
    assert "규칙에 맞지 않았습니다" in ext.calls[1] and [r["ok"] for r in lr.trace] == [False, True]


def test_two_bad_outputs_return_none_not_an_exception():
    lr, ext, _ = make(lambda p: json.dumps({"question": "짧"}))
    d, rec = lr.call("tech_retry", 3, "gen:retry", validate=Q, **FILL)
    assert d is None and rec["error"] and len(ext.calls) == 2


def test_connection_failure_is_not_retried_and_returns_none():
    lr, ext, _ = make(lambda p: (_ for _ in ()).throw(LLMError("down")))
    d, rec = lr.call("tech_retry", 3, "gen:retry", validate=Q, **FILL)
    assert d is None and "down" in rec["error"]


def test_auth_error_stops():
    lr, *_ = make(lambda p: (_ for _ in ()).throw(AuthError("401")))
    with pytest.raises(AuthError):
        lr.call("tech_retry", 3, "gen:retry", validate=Q, **FILL)


def test_banned_words_are_blocked_before_going_external():
    lr, ext, _ = make(lambda p: "{}")
    lr.banned = ["지원자-이름"]
    with pytest.raises(RoutingViolation):
        lr.call("tech_retry", 3, "gen:retry", validate=Q, **{**FILL, "answer": "저는 지원자-이름 입니다"})
    assert ext.calls == []


def test_trace_keeps_no_prompt_or_answer_text():
    lr, *_ = make(lambda p: json.dumps({"question": "외부 질문입니다 어떻게 하시겠어요?"}))
    lr.call("tech_retry", 3, "gen:retry", validate=Q, **{**FILL, "answer": "비밀 답변 원문"})
    assert "비밀 답변 원문" not in json.dumps(lr.trace, ensure_ascii=False)
    assert {"purpose", "provider", "model", "min_tier", "seconds", "attempt", "ok", "prompt_version"} <= set(lr.trace[0])


def test_unfilled_prompt_slot_is_an_error():
    lr, *_ = make(lambda p: "{}")
    with pytest.raises(KeyError):
        lr.call("tech_retry", 3, "gen:retry", reason="r")
