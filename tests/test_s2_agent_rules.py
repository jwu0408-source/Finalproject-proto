"""S2 면접관 에이전트의 상한 규칙(순수): 도구가 거절해야 하는 선들. DB·LLM 없음."""
import pytest

from interview_app.config import load_settings
from interview_app.s2 import agent_rules as AR

S = load_settings()
TOPICS = ["MED", "DRN", "TKT", "PAY"]


def turn(item, kind, topic=None, seq=0, total=70.0, track="tech", meta=None, skipped=False, parse_error=False):
    ev = {"total": None if (skipped or parse_error) else total, "skipped": skipped, "parse_error": parse_error, "ce_answer_relevance": 0.9}
    if track == "nontech":
        ev = {"total": None}
    return {"item": item, "kind": kind, "track": track, "topic": topic, "topic_seq": seq, "eval": ev, "meta": meta or {}}


def state(turns, **kw):
    base = {"turns": turns, "topics": TOPICS, "topic_seq": max([t["topic_seq"] for t in turns if t["track"] == "tech"] or [0]),
            "ct_band": "중", "cur_band": "중", "retried": False}
    base.update(kw)
    return base


Q12 = [turn(1, "q1", track="nontech", seq=0), turn(2, "q2", track="nontech", seq=0)]


def ok(kind, st, topic=None, difficulty=None):
    plan, why = AR.plan_write(kind, topic, difficulty, st, S)
    assert why is None, why
    return plan


def no(kind, st, topic=None, difficulty=None):
    plan, why = AR.plan_write(kind, topic, difficulty, st, S)
    assert plan is None and why
    return why


def test_flag_is_off_by_default_and_only_the_environment_turns_it_on(monkeypatch):
    monkeypatch.delenv("AGENT_LEAD_S2", raising=False)
    assert not AR.agent_on(S) and AR.graph_version(S) == S.get("interview.graph_version")
    monkeypatch.setenv("AGENT_LEAD_S2", "1")
    assert AR.agent_on(S) and AR.graph_version(S) == S.get("interview.agent.graph_version") != S.get("interview.graph_version")
    monkeypatch.setenv("AGENT_LEAD_S2", "0")
    assert not AR.agent_on(S)


def test_main_needs_a_listed_unused_topic_and_maps_to_the_rule_state_fields():
    st = state(Q12)
    assert "topic은" in no("main", st, topic="없는주제") and "topic은" in no("main", st, topic=None)
    p = ok("main", st, topic="TKT", difficulty="상")
    assert p.next_kind == "main" and p.updates == {"next_kind": "main", "topic_i": 2, "retried": False, "retry_lowered": False, "cur_band": "상"}
    used = Q12 + [turn(3, "main", "TKT", seq=1)]
    assert "이미 쓴 주제" in no("main", state(used), topic="TKT")                  # 쓰지 않은 주제가 남아 있으면 같은 주제 main 재요청 금지
    all_used = Q12 + [turn(3 + i, "main", t, seq=1 + i) for i, t in enumerate(TOPICS)]
    assert ok("main", state(all_used), topic="MED")                                           # 주제를 모두 썼으면 다시 가능


def test_difficulty_must_be_a_known_band():
    assert "난이도" in no("main", state(Q12), topic="MED", difficulty="최상")


def test_followups_need_the_right_predecessor_and_stop_at_depth_two():
    main = Q12 + [turn(3, "main", "MED", seq=1, total=80)]
    assert ok("f1", state(main)).updates == {"next_kind": "f1", "cur_band": "상"}          # 꼬리는 기본으로 난이도를 한 단계 올림(규칙판과 같음)
    assert "직전 문항이" in no("f2", state(main))                                          # f2는 직전이 f1일 때만
    f1 = main + [turn(4, "f1", "MED", seq=1, total=75)]
    assert ok("f2", state(f1)).next_kind == "f2"
    assert "이미 했습니다" in no("f1", state(f1))
    f2 = f1 + [turn(5, "f2", "MED", seq=1, total=60)]
    assert "이미 했습니다" in no("f2", state(f2))                                         # 깊이 3은 없음
    assert "이미 했습니다" in no("f1", state(f2))


def test_retry_once_per_topic_never_back_to_back_and_maps_reasons():
    main = Q12 + [turn(3, "main", "MED", seq=1, total=20)]
    p = ok("retry_rephrase", state(main))
    assert p.updates == {"next_kind": "retry", "retried": True, "retry_of": "main", "retry_reason": "low", "cur_band": "하", "retry_lowered": True}
    p = ok("retry_narrow", state(main))
    assert p.updates == {"next_kind": "retry", "retried": True, "retry_of": "main", "retry_reason": "off_target"}
    assert "주제당 1회" in no("retry_narrow", state(main, retried=True))
    after = main + [turn(4, "retry", "MED", seq=1, total=50, meta={"retry_of": "main"})]
    assert "연달아" in no("retry_narrow", state(after))
    assert ok("f1", state(after)).next_kind == "f1"                                      # 재질문 뒤 꼬리는 가능(본 질문 깊이를 이어받음)
    low_band = state(main, cur_band="하")
    assert ok("retry_rephrase", low_band).updates["retry_lowered"] is False                # 이미 '하'면 낮추지 않음


def test_closed_topic_and_unevaluated_answers_block_follow_ups():
    main = Q12 + [turn(3, "main", "MED", seq=1, total=80)]
    assert "닫았습니다" in no("f1", state(main, ag_closed_seq=1))
    silent = Q12 + [turn(3, "main", "MED", seq=1, skipped=True)]
    assert "평가되지 않아" in no("f1", state(silent)) and "평가되지 않아" in no("retry_narrow", state(silent))
    assert "이어갈 주제가 없습니다" in no("f1", state(Q12))


def test_pending_question_blocks_everything_and_supp_is_demanded_by_code():
    main = Q12 + [turn(3, "main", "MED", seq=1)]
    assert "아직 답하지" in no("main", state(main, ag_pending=True), topic="DRN")
    failed = Q12 + [turn(3, "main", "MED", seq=1, parse_error=True)]
    assert "보충 질문" in no("main", state(failed), topic="DRN") and "보충 질문" in no("f1", state(failed))
    p = ok("supp", state(failed))
    assert p.next_kind == "supp" and p.updates == {"next_kind": "supp", "supp_of": 3}
    assert "필요한 문항이 없습니다" in no("supp", state(main))


def test_item_caps_total_and_technical():
    ten = Q12 + [turn(3 + i, "main", TOPICS[i % 4], seq=1 + i) for i in range(8)]
    assert "문항 수 상한" in no("main", state(ten), topic="MED")
    eight_tech_nine = Q12[:1] + [turn(2, "q2", track="nontech")] + [turn(3 + i, "main", TOPICS[i % 4], seq=1 + i) for i in range(8)]
    assert len(eight_tech_nine) == 10
    nine = Q12 + [turn(3 + i, "main", TOPICS[i % 4], seq=1 + i) for i in range(7)]
    assert ok("main", state(nine), topic="DRN").kind == "main"                            # 9번째 문항은 가능
    # 기술 문항 상한: 보충 질문 등으로 문항은 남아도 기술 8개를 넘길 수 없다
    cap = S.get("interview.agent.tech_items_max")
    many = [turn(1, "q1", track="nontech")] + [turn(2 + i, "main", TOPICS[i % 4], seq=1 + i) for i in range(cap)]
    assert "기술 문항 상한" in no("main", state(many), topic="MED")


def test_unknown_kind_is_refused():
    assert "kind는" in no("main2", state(Q12), topic="MED")


def test_end_is_allowed_only_when_the_contract_is_met():
    ten = Q12 + [turn(3 + i, "main", TOPICS[i % 4], seq=1 + i) for i in range(8)]
    assert AR.check_end(state(ten), S) is None and AR.interview_finished(state(ten), S)
    nine = Q12 + [turn(3 + i, "main", TOPICS[i % 4], seq=1 + i) for i in range(7)]
    assert "9문항" in AR.check_end(state(nine), S) and not AR.interview_finished(state(nine), S)
    assert "답변을 받지" in AR.check_end(state(ten, ag_pending=True), S)
    failed = ten[:-1] + [turn(10, "main", "PAY", seq=8, parse_error=True)]
    assert "보충 질문" in AR.check_end(state(failed), S)


def test_answer_for_the_agent_is_masked_and_cut():
    t = AR.mask_for_agent("제 이름은 홍길동이고   서울대에서 공부했습니다. " + "가" * 700, ["홍길동", "서울대"], 100)
    assert "홍길동" not in t and "서울대" not in t and t.count("[가림]") == 2 and len(t) <= 101 and t.endswith("…")
    assert AR.mask_for_agent("", [], 10) == ""


def test_score_view_gives_numbers_and_only_a_checked_tier3_weakness():
    ev = {"total": 55.0, "ce_answer_relevance": 0.8, "scores": {"accuracy": 10}, "weaknesses": [{"point": "근거가 약함", "judge_ok": True}], "skipped": False}
    assert AR.score_view(ev, True)["weakness"] == "근거가 약함"
    assert "weakness" not in AR.score_view(ev, False)                                   # tier 1·2 근거 문항: 문장은 안 돌려줌
    assert "weakness" not in AR.score_view({**ev, "weaknesses": [{"point": "x", "judge_ok": False}]}, True)


def test_doc_id_exempt_from_scrub_and_guard():
    """문서 ID는 에이전트가 보는 것이다. forbid 목록에 ID 접두어(INC-PAY)가 있어도 ID 글자는 가리지 않고 가드도 걸리지 않는다. 다른 금지 낱말은 그대로 막는다."""
    from interview_app.s2.agent import make_guard
    from interview_app.llm.tool_chat import GuardViolation
    words = ["INC-PAY", "PRJ-PAY", "솔빛마켓"]
    t = "문서 PRJ-PAY-3C#s6 와 INC-PAY-04#s9, 솔빛마켓 정산"
    out = AR.scrub_words(t, words)
    assert "PRJ-PAY-3C#s6" in out and "INC-PAY-04#s9" in out and "솔빛마켓" not in out
    g = make_guard(words)
    g("문서 PRJ-PAY-3C#s6 와 INC-PAY-04#s9")
    with pytest.raises(GuardViolation):
        g(t)
