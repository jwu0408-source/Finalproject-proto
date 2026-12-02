

def test_profile_without_thinking_sends_only_effort_and_keeps_old_profiles():
    """haiku-5-5는 thinking.type을 받지 않는다(400, 실측). thinking이 없는 프로필은 effort만 보낸다."""
    from interview_app.llm.providers import AnthropicProvider
    p = AnthropicProvider("m", profiles={"quick": {"effort": "low"}, "eval": {"thinking": "adaptive", "effort": "medium"}})
    assert p._profile_fields("quick") == {"output_config": {"effort": "low"}}
    assert p._profile_fields("eval") == {"thinking": {"type": "adaptive"}, "output_config": {"effort": "medium"}}
    assert p._profile_fields(None) == {} and p._profile_fields("없는 이름") == {}
