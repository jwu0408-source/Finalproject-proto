"""S3 verify V1~V10 (S3 종합 평가 TRD v0.2 4.3). DB·LLM 없음."""
from interview_app.s3.schemas import FinalJudge, Point, Ref, TalentItem
from interview_app.s3.verify import VerifyCtx, retry_prompt, verify

ANS3 = "멱등 키를 만들어 같은 키의 요청은 한 번만 처리하도록 구현했습니다"
ANS4 = "재시도 때 같은 응답을 돌려주도록 결과를 저장해 두었습니다"


def ctx(**kw):
    base = dict(turn_answers={3: ANS3, 4: ANS4}, tail_items={4}, coding_slots={1, 2, 3}, screening_ids={"HRQ-BE-TKT-R1"},
                resume_skill_ids={"11"}, resume_essay_ids={"기술수행경험"},
                resume_text="[resume_skill:11] 백엔드: Python, FastAPI — 주문 API 설계\n[resume_essay:기술수행경험] 중복 주문을 막는 규칙을 구현했습니다",
                talent_ids={"OWN", "COL", "INT", "CUS", "GRW"}, algo_keys={"heap", "shortest", "dp"}, forbid_words=["기밀방식"], gate_pass=True)
    base.update(kw)
    return VerifyCtx(**base)


def pt(text="멱등 처리를 직접 설계해 설명했다", refs=None, **kw):
    return Point(text=text, refs=refs or [Ref(src="turn", id="3", quote=ANS3[:20])], **kw)


def judge(**kw):
    base = dict(tech_strengths=[pt(), pt("근거를 들어 한계까지 설명했다", [Ref(src="turn", id="4", quote=ANS4[:15])])],
                tech_weaknesses=[], nontech=[TalentItem(talent_id="OWN", label="드러남", text="책임을 지고 끝까지 처리했다",
                                                        refs=[Ref(src="turn", id="3", quote=ANS3[:15])])],
                overall="기술 근거가 분명했다", conclusion="recommend", conclusion_reason="직무 역량이 충분해 보인다",
                conclusion_refs=[Ref(src="turn", id="3"), Ref(src="turn", id="4")])
    base.update(kw)
    return FinalJudge(**base)


def rules(res):
    return {d["rule"] for d in res.dropped}


def test_clean_judge_passes_untouched():
    r = verify(judge(), ctx(), final=True)
    assert r.dropped == [] and r.hold_reason is None and not r.needs_retry and len(r.judge.tech_strengths) == 2


def test_v1_quote_not_in_that_answer_drops_the_item():
    j = judge(tech_strengths=[pt(refs=[Ref(src="turn", id="3", quote="답변에 없는 지어낸 인용 문장입니다")]), pt()])
    r = verify(j, ctx(), final=True)
    assert "V1" in rules(r) and len(r.judge.tech_strengths) == 1


def test_v2_ref_outside_the_application_and_unknown_talent_drop_the_item():
    j = judge(tech_strengths=[pt(refs=[Ref(src="turn", id="9")]), pt(refs=[Ref(src="screening", id="HRQ-NOPE")]), pt()],
              nontech=[TalentItem(talent_id="XXX", label="일부", text="x", refs=[Ref(src="turn", id="3")])])
    r = verify(j, ctx(), final=True)
    assert rules(r) - {"V5"} == {"V2"} and len(r.judge.tech_strengths) == 1 and r.judge.nontech == []


def test_v3_numbers_scores_and_recommend_words_are_retry_then_drop():
    j = judge(tech_strengths=[pt("점수가 높았고 매우 좋았다"), pt("3회 반복해서 설명했다"), pt("추천할 만한 설명이었다"), pt()])
    first = verify(j, ctx(), final=False)
    assert set(first.retry) - {"V5"} == {"V3"} and len(first.retry["V3"]) == 3 and len(first.judge.tech_strengths) == 4
    last = verify(j, ctx(), final=True)
    assert len(last.judge.tech_strengths) == 1 and rules(last) - {"V5"} == {"V3"}


def test_conclusion_reason_may_use_the_word_recommend_but_not_numbers():
    ok = verify(judge(conclusion_reason="직무 역량이 충분해 추천한다"), ctx(), final=False)
    assert not ok.needs_retry
    bad = verify(judge(conclusion_reason="3점 차이로 추천한다"), ctx(), final=False)
    assert "V3" in bad.retry


def test_v4_correctness_verdict_on_a_tail_question_is_retry_then_drop():
    j = judge(tech_strengths=[pt("꼬리 답변이 정확했다", [Ref(src="turn", id="4", quote=ANS4[:15])]), pt()])
    assert "V4" in verify(j, ctx(), final=False).retry
    assert len(verify(j, ctx(), final=True).judge.tech_strengths) == 1
    ok = judge(tech_strengths=[pt("본 질문 답변이 정확했다"), pt()])                     # 본 질문(3번)에 대한 말은 해당 없음
    assert "V4" not in verify(ok, ctx(), final=False).retry


def test_v5_needs_two_matching_refs_and_failing_after_retry_holds_the_conclusion():
    j = judge(conclusion_refs=[Ref(src="turn", id="3")])
    r1 = verify(j, ctx(), final=False)
    assert "V5" in r1.retry
    r2 = verify(j, ctx(), final=True)
    assert r2.hold_reason and "V5" in rules(r2) and r2.judge.conclusion == "recommend"      # 결론만 hold, 내용은 그대로
    mism = judge(conclusion="not_recommend", conclusion_refs=[Ref(src="turn", id="3"), Ref(src="turn", id="4")])
    assert "V5" in verify(mism, ctx(), final=False).retry                                 # 비추천인데 근거가 모두 강점


def test_v6_forbidden_words_and_v8_coding_rules():
    j = judge(tech_strengths=[pt("기밀방식으로 풀었다"), pt("그래프 탐색 응용을 정확히 구현했다", [Ref(src="coding", id="3")], algo_types=["shortest"]),
                              pt("2번 문제를 잘 풀었다", [Ref(src="coding", id="2")], algo_types=["heap"]),
                              pt("응용 문제를 풀었다", [Ref(src="coding", id="1")], algo_types=[]),
                              pt("유형이 목록 밖이다", [Ref(src="coding", id="1")], algo_types=["nope"])])
    r = verify(j, ctx(), final=False)
    assert set(r.retry) - {"V5"} == {"V3", "V6", "V8"} and len(r.retry["V8"]) == 3          # 문제 번호의 숫자는 V3에도 걸림
    last = verify(j, ctx(), final=True)
    assert [p.text for p in last.judge.tech_strengths] == ["그래프 탐색 응용을 정확히 구현했다"]


def test_v7_extra_interview_needs_two_or_three_questions():
    j = judge(conclusion="extra_interview", conclusion_refs=[Ref(src="turn", id="3"), Ref(src="turn", id="4")], followup_questions=["하나만"])
    assert "V7" in verify(j, ctx(), final=False).retry
    assert verify(j, ctx(), final=True).hold_reason
    fine = judge(conclusion="extra_interview", conclusion_refs=[Ref(src="turn", id="3"), Ref(src="turn", id="4")], followup_questions=["가", "나"])
    assert not verify(fine, ctx(), final=False).needs_retry


def test_v9_resume_match_without_a_real_resume_quote_only_loses_the_comparison():
    ok = pt(refs=[Ref(src="resume_skill", id="11", quote="Python, FastAPI"), Ref(src="coding", id="3")], resume_match="일치", algo_types=["dp"])
    bad = pt(refs=[Ref(src="resume_skill", id="11", quote="Kubernetes 운영 경험"), Ref(src="coding", id="3")], resume_match="일치", algo_types=["dp"])
    none = pt(refs=[Ref(src="coding", id="3")], resume_match="이력서보다 낮음", algo_types=["dp"])
    r = verify(judge(tech_strengths=[ok, bad, none]), ctx(), final=True)
    assert [p.resume_match for p in r.judge.tech_strengths] == ["일치", "해당 없음", "해당 없음"] and len(r.judge.tech_strengths) == 3
    assert rules(r) - {"V5"} == {"V9"}


def test_v10_recommend_without_gate_is_held_without_retry():
    r = verify(judge(), ctx(gate_pass=False), final=False)
    assert r.hold_reason == "점수 기준 미충족" and not r.needs_retry
    assert verify(judge(conclusion="not_recommend", tech_weaknesses=[pt()], conclusion_refs=[Ref(src="turn", id="3"), Ref(src="turn", id="3")]),
                  ctx(gate_pass=False), final=True).hold_reason is None


def test_everything_dropped_means_no_conclusion():
    j = judge(tech_strengths=[pt(refs=[Ref(src="turn", id="3", quote="없는 인용입니다 정말로 없습니다")])], tech_weaknesses=[])
    r = verify(j, ctx(), final=True)
    assert r.conclusion_null and r.judge.tech_strengths == []


def test_retry_prompt_names_rules_without_applicant_text():
    txt = retry_prompt({"V3": ["tech_strengths[0]"], "V5": ["conclusion"]})
    assert "V3" not in txt and "숫자" in txt and "tech_strengths[0]" in txt and "결론 근거" in txt
