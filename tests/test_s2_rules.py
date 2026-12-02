"""S2 기술 점수 계산·분기·난이도 이동 (RAG TRD 분기와 난이도·기술 점수 100점, 1109r 보충 질문). DB·LLM 없음."""
import pytest

from interview_app.config import load_settings
from interview_app.s2 import rules as R

S = load_settings()


def turn(item, kind, total, band="중", track="tech", **kw):
    ev = {"total": total, "ce_answer_relevance": kw.pop("ce", None), "skipped": kw.pop("skipped", False),
          "parse_error": kw.pop("parse_error", False)}
    return {"item": item, "kind": kind, "track": track, "band": band, "meta": kw.pop("meta", {}), "eval": ev, **kw}


def test_max_path_sum_in_settings_matches_the_formula():
    assert R.best_path_ref(S) == S.get("interview.max_path_sum") == 10.1


def test_best_possible_path_scores_100():
    kinds = ["main", "f1", "f2"] * 3
    turns = [turn(i + 3, kinds[i], 100, "상") for i in range(8)]
    sc = R.tech_score(turns, S)
    assert sc["score"] == 100.0 and not sc["provisional"]


def test_weights_apply_band_and_depth():
    sc = R.tech_score([turn(3, "main", 75, "중"), turn(4, "f1", 75, "중")], S)
    want = (75 * 0.8 * 1.0 + 75 * 0.8 * 1.3) / 10.1
    assert sc["score"] == round(want, 1) and [r["v"] for r in sc["rows"]] == [0.8, 1.04]


def test_nontech_turns_have_no_score():
    sc = R.tech_score([turn(1, "q1", None, None, track="nontech"), turn(2, "q2", None, None, track="nontech")], S)
    assert sc["rows"] == [] and sc["score"] == 0


def test_silent_answer_is_zero_but_not_provisional():
    sc = R.tech_score([turn(3, "main", 0, skipped=True)], S)
    assert sc["score"] == 0 and not sc["provisional"]


def test_failed_evaluation_without_supp_is_unmeasured_and_provisional():
    sc = R.tech_score([turn(3, "main", None, parse_error=True), turn(4, "main", 80)], S)
    assert sc["provisional"] and sc["unmeasured"] == [3]


def test_supplementary_question_replaces_the_original_with_its_bd():
    turns = [turn(3, "main", None, "상", parse_error=True),
             turn(4, "supp", 80, "상", meta={"supp_of": 3}, supp_of=3)]
    sc = R.tech_score(turns, S)
    assert not sc["provisional"] and len(sc["rows"]) == 1
    assert sc["rows"][0]["item"] == 3 and sc["rows"][0]["supp_item"] == 4 and sc["rows"][0]["v"] == 1.0   # 원래 문항(본 질문·상)의 B·D
    assert sc["score"] == round(80 * 1.0 / 10.1, 1)


def test_supp_of_a_followup_inherits_followup_depth():
    turns = [turn(3, "main", 90, "상"), turn(4, "f1", None, "상", parse_error=True),
             turn(5, "supp", 60, "상", meta={"supp_of": 4}, supp_of=4)]
    rows = {r["item"]: r for r in R.tech_score(turns, S)["rows"]}
    assert rows[4]["v"] == 1.3 and 5 not in rows


def test_supp_does_not_count_toward_ten_items():
    turns = [turn(i, "main", 80) for i in range(1, 11)] + [turn(11, "supp", 70, meta={"supp_of": 3}, supp_of=3)]
    assert R.count_items(turns) == 10


# ── 분기 ───────────────────────────────────────────────
def st(**kw):
    return {"topic_i": 0, "retried": False, "ct_band": "중", "cur_band": "중", **kw}


def test_q1_then_q2_then_first_main_topic():
    assert R.decide(st(), [turn(1, "q1", None, None, track="nontech")], S) == {"next_kind": "q2"}
    r = R.decide(st(), [turn(1, "q1", None, None, track="nontech"), turn(2, "q2", None, None, track="nontech")], S)
    assert r["next_kind"] == "main" and r["topic_i"] == 0


def test_high_relevant_goes_deeper_and_raises_band():
    r = R.decide(st(), [turn(3, "main", 75, ce=0.9)], S)
    assert r == {"next_kind": "f1", "cur_band": "상"}
    assert R.decide(st(cur_band="상"), [turn(3, "main", 90, "상", ce=0.9)], S)["cur_band"] == "상"   # 상은 그대로


def test_followup_chain_ends_at_depth_two():
    assert R.decide(st(), [turn(3, "main", 80), turn(4, "f1", 80)], S)["next_kind"] == "f2"
    assert R.decide(st(), [turn(3, "main", 80), turn(4, "f1", 80), turn(5, "f2", 99)], S)["next_kind"] == "main"


def test_high_but_off_target_retries_once_then_moves_on():
    r = R.decide(st(), [turn(3, "main", 80, ce=0.3)], S)
    assert r["next_kind"] == "retry" and r["retry_reason"] == "off_target" and r["retry_of"] == "main"
    assert R.decide(st(retried=True), [turn(3, "main", 80, ce=0.3)], S)["next_kind"] == "main"


def test_low_main_retries_with_lower_band_and_keeps_it_for_next_topic():
    r = R.decide(st(), [turn(3, "main", 10)], S)
    assert r["next_kind"] == "retry" and r["retry_reason"] == "low" and r["cur_band"] == "하" and r["retry_lowered"] is True
    r = R.decide(st(cur_band="하", ct_band="하"), [turn(3, "main", 10, "하")], S)
    assert r["cur_band"] == "하" and r["retry_lowered"] is False                                    # 하는 그대로
    assert R.decide(st(retried=True), [turn(3, "main", 10)], S)["next_kind"] == "main"            # 재질문은 주제당 1회


def test_middle_scores_move_to_another_topic_without_band_change():
    r = R.decide(st(topic_i=1), [turn(3, "main", 35)], S)
    assert r == {"next_kind": "main", "topic_i": 2, "retried": False}


def test_retry_of_followup_continues_the_original_depth():
    last = turn(5, "retry", 80, ce=0.9, meta={"retry_of": "f1"})
    assert R.decide(st(retried=True), [turn(3, "main", 80), turn(4, "f1", 20), last], S)["next_kind"] == "f2"


def test_ends_after_ten_items():
    assert R.decide(st(), [turn(i, "main", 80) for i in range(1, 11)], S) == {"next_kind": "end"}


def test_failed_evaluation_asks_a_supplementary_question_even_at_item_ten():
    turns = [turn(i, "main", 80) for i in range(1, 10)] + [turn(10, "main", None, parse_error=True)]
    assert R.decide(st(), turns, S) == {"next_kind": "supp", "supp_of": 10}


def test_supp_result_continues_as_the_original_question_would():
    turns = [turn(3, "main", None, parse_error=True), turn(4, "supp", 80, meta={"supp_of": 3}, supp_of=3, ce=0.9)]
    assert R.decide(st(), turns, S)["next_kind"] == "f1"


def test_supp_also_failing_leaves_it_unmeasured_and_moves_on():
    turns = [turn(3, "main", None, parse_error=True), turn(4, "supp", None, meta={"supp_of": 3}, supp_of=3, parse_error=True)]
    assert R.decide(st(), turns, S)["next_kind"] == "main"                                        # 보충도 실패 → 다음 주제, 점수는 provisional


def test_silent_answer_moves_on_without_supp():
    assert R.decide(st(), [turn(3, "main", 0, skipped=True)], S)["next_kind"] == "main"


def test_rrf_lists_fuses_rankings_without_import_errors():
    """다개념 답변의 RAG-Fusion 경로(rrf_lists)는 가짜 분석(개념 1개)에서는 안 타서, 실제 구성의 꼬리 질문에서 처음 ImportError가 났던 것."""
    from interview_app.s2.graph import rrf_lists
    out = rrf_lists([[1, 2, 3], [3, 2, 1], [2, 9]])
    assert set(out) == {1, 2, 3, 9} and out[0] == 2          # 세 목록에서 위쪽에 자주 있는 2가 1위
    assert rrf_lists([]) == []
