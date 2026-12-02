"""tools/decision_eval.py — S2 다음 질문 결정 비교 평가(규칙판 vs 에이전트판). 외부 호출·DB 없이 FakeToolChat 으로 돈다."""
import csv
import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage

from interview_app.config import load_settings
from interview_app.llm.tool_chat import FakeToolChat
from interview_app.s2 import agent as AG

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("decision_eval", ROOT / "tools" / "decision_eval.py")
DE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(DE)

S = load_settings()
CASES = DE.load_cases()
PROFILES = DE.load_profiles()
BY_ID = {c["case_id"]: c for c in CASES}
NOCALL = dict(p_search=0.0, p_bad=0.0, p_end_topic=0.0, p_diff=0.0, p_difficulty=0.0)


def decision(cid):
    return DE.rule_decision(DE.build_state(BY_ID[cid], PROFILES[BY_ID[cid]["profile"]]), S)


def scripted(script):
    """모든 건에 같은 대본 모델을 쓰는 make_llm. 만든 모델을 모아 둔다(받은 글 확인용)."""
    made = []

    def make(case, run, st):
        m = FakeToolChat(script=script)
        made.append(m)
        return m
    make.made = made
    return make


def test_case_set_follows_the_rules_and_covers_the_situations():
    assert DE.check_cases(CASES, PROFILES, DE.corpus_docs()) == []                         # expected 없음 · 근거 문서는 공개 tier 3·0만 · tier 1·2 문장 복사 없음
    assert 20 <= len(CASES) <= 40
    assert {c["answer_type"] for c in CASES} >= {"strong", "ok", "weak", "offtopic", "silent", "eval_fail"}
    kinds = {h["kind"] for c in CASES for h in c["history"]}
    assert kinds >= {"main", "f1", "f2", "retry"}
    assert any(len(c["history"]) >= 8 for c in CASES) and any(len(c["history"]) == 7 for c in CASES)      # 문항 수 경계(9문항째·10문항 끝)
    assert not any("expected" in json.dumps(c, ensure_ascii=False) for c in CASES)


def test_check_catches_tier_1_2_evidence_and_copied_tier_sentences():
    secret = "정산 서비스는 매일 새벽 원장 분개를 읽어 판매자별 지급 명세를 만들고 지급 배치는 별도로 돈다."
    docs = {"PRJ-OK-3": {"tier": "3", "doc_type": "project", "disclosure": "public", "text": ""},
            "PRJ-SEC-2": {"tier": "2", "doc_type": "project", "disclosure": "public", "text": secret + "\n다른 문장"},
            "ADM-0": {"tier": "3", "doc_type": "project", "disclosure": "internal", "text": ""}}
    ok = {"case_id": "X", "profile": "P1", "evidence": ["PRJ-OK-3"], "history": []}
    assert DE.check_cases([ok], PROFILES, docs) == []
    assert any("tier=2" in b for b in DE.check_cases([{**ok, "evidence": ["PRJ-SEC-2"]}], PROFILES, docs))
    assert any("tier=3" in b for b in DE.check_cases([{**ok, "evidence": ["ADM-0"]}], PROFILES, docs))
    assert any("tier 1·2" in b for b in DE.check_cases([{**ok, "history": [{"answer": "참고 " + secret}]}], PROFILES, docs))
    assert any("expected" in b for b in DE.check_cases([{**ok, "expected": "f1"}], PROFILES, docs))


def test_rule_decisions_are_rules_decide_results_in_decision_form():
    assert decision("C01") == {"kind": "f1", "topic": "TKT", "difficulty": "상", "doc_ids": [], "focus": ""}      # 높은 점수 → 꼬리, 난이도 한 단계 위
    assert (decision("C03")["kind"], decision("C03")["difficulty"]) == ("retry_rephrase", "하")                    # 낮은 점수 본 질문 → 쉽게 바꾼 재질문
    assert decision("C05")["kind"] == "retry_narrow"                                                              # 점수는 높지만 동문서답 → 범위를 좁힌 재질문
    assert (decision("C09")["kind"], decision("C09")["topic"]) == ("main", "PAY")                                 # 재질문 기준과 같은 점수는 재질문 안 함 → 다음 주제
    assert decision("C10")["kind"] == "retry_rephrase"
    assert (decision("C15")["kind"], decision("C15")["topic"]) == ("main", "PAY")                                 # 꼬리 깊이 끝 → 다음 주제
    assert decision("C22")["kind"] == "end" and decision("C24")["kind"] == "supp"
    assert (decision("C23")["kind"], decision("C23")["topic"]) == ("main", "TKT")                                 # 주제를 다 쓰면 처음부터 다시
    for c in CASES:                                                                                               # 건의 상태에서 rules.decide 를 직접 불러도 같은 종류
        st = DE.build_state(c, PROFILES[c["profile"]])
        nk = DE.RL.decide({k: st[k] for k in ("topic_i", "retried", "cur_band", "ct_band")}, st["turns"], S)["next_kind"]
        assert {"retry": ("retry_narrow", "retry_rephrase")}.get(nk, (nk,)).count(decision(c["case_id"])["kind"]) == 1


def test_history_messages_reuse_the_agent_prompt_and_context_and_are_valid_for_every_case():
    for c in CASES:
        prof = PROFILES[c["profile"]]
        st = DE.build_state(c, prof)
        ag = DE.make_agent(prof, S, FakeToolChat(script=lambda m: AIMessage(content="")))
        msgs = DE.history_messages(c, st, ag, S)
        assert AG.sanity(msgs)                                                                                    # 모든 tool_use 에 tool_result 가 있다
        assert msgs[0].content == ag.system_prompt() and "남은 문항 8개" in msgs[1].content                      # agent.py 의 system_prompt·context 그대로(1·2번 직후 문맥)
        assert msgs[-1].type == "tool" and "items_done" in msgs[-1].content


def test_fake_run_exercises_reject_then_one_retry_for_every_case():
    p = DE.FakeParams(**{**NOCALL, "p_bad": 1.0})                                                                 # 첫 결정은 반드시 코드가 거절하는 요청
    recs = DE.run_eval(CASES, PROFILES, S, runs=1, make_llm=DE.make_fake_llm(p, 1), mode="fake")
    agent = [r for r in recs if r["engine"] == "agent"]
    assert len(agent) == len(CASES) and all(r["status"] == "ok" and len(r["rejects"]) == 1 and r["llm_calls"] == 2 and len(r["tools"]) == 2 for r in agent)
    assert all(r["rejects"][0]["reason"] for r in agent)                                                          # 거절 사유가 기록된다
    rules = [r for r in recs if r["engine"] == "rule"]
    assert all(r["llm_calls"] == 0 and r["status"] == "ok" for r in rules) and {r["graph_version"] for r in agent} == {S.get("interview.agent.graph_version")}


def test_a_second_rejection_ends_the_run_with_no_third_request():
    bad = scripted(lambda m: DE._call("ask_candidate", {"question_id": "q99"}, f"x{len(m)}"))
    rec = [r for r in DE.run_eval(CASES[:1], PROFILES, S, runs=1, make_llm=bad, mode="fake") if r["engine"] == "agent"][0]
    assert rec["status"] == "rejected" and len(rec["rejects"]) == 2 and rec["llm_calls"] == 2 and rec["decision"] is None      # 거절 → 재요청 1회 → 또 거절이면 끝


def test_text_only_answers_are_nudged_and_then_invalid_and_calls_never_exceed_the_cap():
    talk = scripted(lambda m: AIMessage(content="글로만 답합니다"))
    rec = [r for r in DE.run_eval(CASES[:1], PROFILES, S, runs=1, make_llm=talk, mode="fake") if r["engine"] == "agent"][0]
    assert rec["status"] == "no_tool" and rec["llm_calls"] == S.get("interview.agent.nudge_max") + 1 <= DE.MAX_LLM
    loop = scripted(lambda m: DE._call("search_evidence", {"query": "q", "scope": "main"}, f"s{len(m)}"))
    rec = [r for r in DE.run_eval(CASES[:1], PROFILES, S, runs=1, make_llm=loop, mode="fake") if r["engine"] == "agent"][0]
    assert rec["status"] == "limit" and rec["llm_calls"] == DE.MAX_LLM and rec["decision"] is None


def test_search_evidence_is_a_middle_step_and_the_first_write_question_stops_the_run():
    seq = iter([("search_evidence", {"query": "근거", "scope": "main", "topic": "PAY"}),
                ("write_question", {"kind": "main", "topic": "PAY", "doc_ids": ["PRJ-PAY-3B"]}), ("end_interview", {"reason": "여기까지 오면 안 된다"})])
    make = scripted(lambda m: DE._call(*next(seq), cid=f"t{len(m)}"))
    rec = [r for r in DE.run_eval([BY_ID["C01"]], PROFILES, S, runs=1, make_llm=make, mode="fake") if r["engine"] == "agent"][0]
    assert rec["tools"] == ["search_evidence", "write_question"] and rec["llm_calls"] == 2 and rec["status"] == "ok"       # 첫 write_question 에서 멈춘다
    assert rec["decision"] == {"kind": "main", "topic": "PAY", "difficulty": "중", "doc_ids": ["PRJ-PAY-3B"], "focus": ""}


def test_end_topic_is_itself_a_decision_and_stops_the_run():
    make = scripted(lambda m: DE._call("end_topic", {"reason": "충분"}, f"t{len(m)}"))
    rec = [r for r in DE.run_eval([BY_ID["C01"]], PROFILES, S, runs=1, make_llm=make, mode="fake") if r["engine"] == "agent"][0]
    assert rec["tools"] == ["end_topic"] and rec["llm_calls"] == 1 and rec["status"] == "ok"                               # 원문: end_topic 요청이 나오면 거기서 멈춘다
    assert (rec["decision"]["kind"], rec["decision"]["topic"]) == ("end_topic", "TKT") and "닫기" in DE.render(rec["decision"], {})


def test_agent_receives_no_tier_1_2_text_and_fake_mode_makes_no_network_calls(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("외부 호출이 시도됐다")
    monkeypatch.setattr(httpx.Client, "request", boom)
    made = []

    def make(case, run, st):
        m = DE.make_fake_llm(DE.FakeParams(), 3)(case, run, st)
        made.append(m)
        return m
    DE.run_eval(CASES, PROFILES, S, runs=1, make_llm=make, mode="fake")
    seen = "\n".join(t for m in made for t in m.seen)
    assert "당신은 채용 화상 면접의 면접관입니다" in seen and "주제 후보" in seen
    probe = {"case_id": "SEEN", "profile": "P1", "evidence": [], "history": [{"answer": seen}]}
    assert DE.check_cases([probe], PROFILES, DE.corpus_docs()) == []                                              # 에이전트가 받은 글 전체에 tier 1·2 문장이 없다


def test_run_writes_records_summary_with_settings_and_hashes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(httpx.Client, "request", lambda *a, **k: (_ for _ in ()).throw(AssertionError("외부 호출")))
    assert DE.main(["--fake", "--runs", "2", "--seed", "5", "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "가짜 모델" in out and "96~288" not in out and "64~192" in out                                        # 예상 호출 수(건 32 × 실행 2 × 1~3)
    recs = [json.loads(x) for x in (tmp_path / "records.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(recs) == len(CASES) * 2 * 2 and {"case_id", "run", "engine", "graph_version", "decision", "rejects", "llm_calls", "seconds", "status"} <= set(recs[0])
    sm = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert sm["설정값"]["interview.branch"] == S.get("interview.branch") and sm["모델"].startswith("fake") and sm["건수"] == len(CASES) and sm["runs"] == 2
    assert sm["graph_version"] == {"rule": S.get("interview.graph_version"), "agent": S.get("interview.agent.graph_version")}
    assert sm["평가셋_sha256"] == DE.sha256(DE.CASES) and sm["에이전트_프롬프트_sha256"] == DE.sha256(AG.PROMPT) and sm["실행_시각"]
    assert sm["설정값"]["interview.agent"] == S.get("interview.agent") and sm["건당_LLM_호출_상한"] == DE.MAX_LLM
    assert (tmp_path / "pair_review.csv").exists() and (tmp_path / "pair_key.json").exists() and (tmp_path / "metrics.json").exists()


def make_records(p_diff=1.0, seed=11):
    p = DE.FakeParams(**{**NOCALL, "p_diff": p_diff})
    return DE.run_eval(CASES, PROFILES, S, runs=3, make_llm=DE.make_fake_llm(p, seed), mode="fake")


def test_pair_files_shuffle_reproducibly_and_the_key_maps_back_and_same_decisions_are_left_out(tmp_path):
    recs = make_records()
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir(), (tmp_path / "c").mkdir()
    k1 = DE.write_pair_review(tmp_path / "a", recs, CASES, PROFILES, S, 7)
    k2 = DE.write_pair_review(tmp_path / "b", recs, CASES, PROFILES, S, 7)
    k3 = DE.write_pair_review(tmp_path / "c", recs, CASES, PROFILES, S, 8)
    assert k1 == k2 and (tmp_path / "a" / "pair_review.csv").read_bytes() == (tmp_path / "b" / "pair_review.csv").read_bytes()    # 같은 시드 → 같은 섞임
    assert k1["assignment"] != k3["assignment"]                                                                  # 다른 시드 → 다른 섞임
    assert {x["가"] for x in k1["assignment"].values()} == {"rule", "agent"}                                     # 가 자리에 두 판이 모두 들어간다(무작위)
    rows = {r["case_id"]: r for r in csv.DictReader(open(tmp_path / "a" / "pair_review.csv", encoding="utf-8-sig", newline=""))}
    assert list(rows) == [c["case_id"] for c in CASES] and "pair_key" not in " ".join(rows["C01"].values())
    docs = DE.corpus_docs()
    for cid, m in k1["assignment"].items():                                                                      # 대응표로 되돌리면 각 판의 결정과 같다
        rule = next(r["decision"] for r in recs if r["case_id"] == cid and r["engine"] == "rule")
        runs = [r["decision"] for r in recs if r["case_id"] == cid and r["engine"] == "agent" and r["status"] == "ok"]
        agent = DE._modal(runs) or next(d for d in runs if DE.key_of(d) != DE.key_of(rule))                      # 불안정 건은 규칙판과 다른 첫 실행의 결정을 보여 준다
        mapped = {"rule": rule, "agent": agent}
        assert rows[cid]["질문_가"] == DE.render(mapped[m["가"]], docs) and rows[cid]["질문_나"] == DE.render(mapped[m["나"]], docs)
        assert DE.key_of(rule) != DE.key_of(agent) and rows[cid]["선택"] == ""
    assert k1["same"] and all(rows[c]["선택"] == "동일" for c in k1["same"]) and not set(k1["same"]) & set(k1["assignment"])


def write_rater(path, picks):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case_id", "상황 요약", "질문_가", "질문_나", "선택", "이유"])
        for cid, pick in picks.items():
            w.writerow([cid, "x", "가", "나", pick, ""])


def test_tally_counts_preferences_and_agreement_between_raters(tmp_path):
    key = {"seed": 1, "assignment": {"A": {"가": "rule", "나": "agent"}, "B": {"가": "agent", "나": "rule"}, "C": {"가": "rule", "나": "agent"},
                                     "D": {"가": "rule", "나": "agent"}}, "same": ["E"], "excluded": {}}
    write_rater(tmp_path / "r1.csv", {"A": "가", "B": "가", "C": "비슷함", "D": "", "E": "동일"})                  # A 규칙판 · B 에이전트판 · C 비슷함
    write_rater(tmp_path / "r2.csv", {"A": "나", "B": "가", "C": "비슷함", "E": "동일"})                            # A 에이전트판 · B 에이전트판 · C 비슷함
    t = DE.tally([tmp_path / "r1.csv", tmp_path / "r2.csv"], key)
    assert t["검토_대상_건"] == 4 and t["동일(제외)"] == 1
    assert t["평가자"]["r1"] == {"채운_건": 3, "에이전트판": 1, "규칙판": 1, "비슷함": 1, "에이전트판_선호비율(비슷함 제외)": 0.5}
    assert t["평가자"]["r2"]["에이전트판"] == 2 and t["평가자"]["r2"]["에이전트판_선호비율(비슷함 제외)"] == 1.0
    assert t["전체"] == {"에이전트판": 3, "규칙판": 1, "비슷함": 2, "에이전트판_선호비율(비슷함 제외)": 0.75}
    assert t["평가자_간_일치"]["r1 × r2"] == {"공통_건": 3, "일치율": 0.667, "카파": 0.5}


def rec(cid, engine, d, status="ok", run=1, **k):
    return {"case_id": cid, "run": run, "engine": engine, "status": status, "decision": d, "rejects": [], "tools": [], "llm_calls": 1 if engine == "agent" else 0,
            "seconds": 0.5 if engine == "agent" else 0.0, **k}


def test_property_metrics_and_agreement_are_computed_from_records():
    sub = [BY_ID["C01"], BY_ID["C03"], BY_ID["C23"]]
    rules = {c["case_id"]: decision(c["case_id"]) for c in sub}
    main = lambda t, band="중": {"kind": "main", "topic": t, "difficulty": band, "doc_ids": [], "focus": ""}                    # noqa: E731
    agent = {"C01": main("PAY"), "C03": rules["C03"], "C23": main("TKT")}                                                           # C01 은 꼬리 대신 새 주제로
    recs = [rec(cid, "rule", rules[cid]) for cid in rules] + [rec(cid, "agent", agent[cid]) for cid in agent]
    m = DE.compare(recs, sub, PROFILES, S)
    assert m["규칙판_에이전트판_일치율"] == round(2 / 3, 3) and [x["case_id"] for x in m["갈린_건"]] == ["C01"]
    pa, pr = m["성질_지표"]["agent"], m["성질_지표"]["rule"]
    assert pr["점수_높을때_꼬리로_간_비율"] == 1.0 and pa["점수_높을때_꼬리로_간_비율"] == 0.0 and pa["n_높은점수"] == 1          # C01 만 '높은 점수'
    assert pa["점수_낮을때_재질문_또는_다른주제_비율"] == 1.0 and pa["n_낮은점수"] == 1                                              # C03
    assert pa["이미_쓴_주제를_다시_고른_비율"] == 0.5 and pa["n_본질문"] == 2                                                       # C23 에서 TKT 재사용, C01 의 PAY 는 새 주제
    assert pa["새_주제가_남았는데_이미_쓴_주제를_고른_비율"] == 0.0 and pa["n_새주제_남은_본질문"] == 1                              # C23 은 주제를 다 써서 재사용이 허용되는 경우
    assert m["건당_평균_LLM호출"] == {"agent": 1, "rule": 0} and m["답변유형별"]["strong"]["건수"] == 1


def test_run_to_run_stability_counts_how_often_the_agent_repeats_itself():
    sub = [BY_ID["C01"]]
    r = decision("C01")
    other = {**r, "kind": "main", "topic": "PAY"}
    recs = [rec("C01", "rule", r, run=1), rec("C01", "rule", r, run=2)] + [rec("C01", "agent", d, run=i + 1) for i, d in enumerate([r, r, other])]
    m = DE.compare(recs, sub, PROFILES, S)
    assert m["실행간_일치율(흔들림)"] == {"agent": round(1 / 3, 3), "rule": 1.0}                                                      # 세 쌍 중 한 쌍만 같다


def test_undecided_runs_are_counted_separately_with_per_version_ratios():
    r = decision("C01")
    sub = [BY_ID["C01"], BY_ID["C03"]]
    r3 = decision("C03")
    recs = ([rec("C01", "rule", r, run=i) for i in (1, 2, 3)] + [rec("C03", "rule", r3, run=i) for i in (1, 2, 3)]
            + [rec("C01", "agent", r, run=1), rec("C01", "agent", None, status="limit", run=2), rec("C01", "agent", r, run=3)]     # 한 번 상한에 걸림
            + [rec("C03", "agent", r3, run=i) for i in (1, 2, 3)])                                                                  # 3회 모두 같은 결정
    j = DE.compare(recs, sub, PROFILES, S)["판별_요약"]
    assert j["agent"]["미결정_실행"] == 1 and j["agent"]["미결정_비율"] == round(1 / 6, 3) and j["agent"]["미결정_사유"] == {"limit": 1}
    assert j["agent"]["모든_실행_같은_결정_건"] == 1 and j["agent"]["모든_실행_같은_결정_건_비율"] == 0.5                                    # 미결정이 낀 건은 '모두 같음'이 아니다
    assert j["rule"]["미결정_비율"] == 0.0 and j["rule"]["모든_실행_같은_결정_건_비율"] == 1.0


def test_three_different_decisions_are_unstable_with_no_representative_but_stay_in_the_review(tmp_path):
    rule = decision("C01")
    a = {**rule, "kind": "main", "topic": "PAY"}
    b = {**rule, "kind": "main", "topic": "MED"}
    assert DE._modal([rule, a, b]) is None and DE._unstable([rule, a, b])
    assert DE._modal([a, rule, a]) == a and not DE._unstable([a, rule, a])                                                           # 둘이 같으면 불안정이 아니다
    assert DE._modal([a, b]) == a and not DE._unstable([a, b])                                                                       # 2회만 결정, 서로 달라도 3회가 모두 다른 건 아님 → 먼저 나온 실행
    recs = [rec("C01", "rule", rule, run=i) for i in (1, 2, 3)] + [rec("C01", "agent", d, run=i + 1) for i, d in enumerate([rule, a, b])]
    m = DE.compare(recs, [BY_ID["C01"]], PROFILES, S)
    assert [u["case_id"] for u in m["불안정_건"]] == ["C01"] and m["판별_요약"]["agent"]["불안정_건"] == ["C01"] and m["갈린_건"] == []
    key = DE.write_pair_review(tmp_path, recs, [BY_ID["C01"]], PROFILES, S, 7)
    assert key["unstable"] == ["C01"] and "C01" in key["assignment"] and key["same"] == []                                          # 검토에서 빼지 않고 표시는 key 에만
    csv_text = (tmp_path / "pair_review.csv").read_text(encoding="utf-8-sig")
    assert "불안정" not in csv_text and "unstable" not in csv_text                                                                   # 평가자가 보는 파일에는 표시가 없다
    row = next(csv.DictReader(open(tmp_path / "pair_review.csv", encoding="utf-8-sig", newline="")))
    shown = {"rule": DE.render(rule, DE.corpus_docs()), "agent": DE.render(a, DE.corpus_docs())}                                    # 규칙판과 다른 첫 실행(a)
    mp = key["assignment"]["C01"]
    assert row["질문_가"] == shown[mp["가"]] and row["질문_나"] == shown[mp["나"]] and row["선택"] == ""


def test_tally_reports_unstable_cases_separately(tmp_path):
    key = {"seed": 1, "assignment": {"A": {"가": "rule", "나": "agent"}, "B": {"가": "agent", "나": "rule"}}, "same": [], "excluded": {}, "unstable": ["B"]}
    write_rater(tmp_path / "r1.csv", {"A": "나", "B": "가"})
    t = DE.tally([tmp_path / "r1.csv"], key)
    assert t["불안정_건_별도"] == {"불안정_건": {"에이전트판": 1, "규칙판": 0, "비슷함": 0}, "나머지_건": {"에이전트판": 1, "규칙판": 0, "비슷함": 0}}


def test_real_mode_is_gated_and_makes_no_call_without_confirmation(tmp_path, monkeypatch, capsys):
    import interview_app.llm.tool_chat as tc
    monkeypatch.setattr(tc, "AnthropicToolChat", lambda *a, **k: (_ for _ in ()).throw(AssertionError("실제 모델을 만들면 안 된다")))
    monkeypatch.setattr(httpx.Client, "request", lambda *a, **k: (_ for _ in ()).throw(AssertionError("외부 호출")))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert DE.main(["--claude", "--runs", "1", "--out", str(tmp_path / "o")]) == 2
    assert "--confirm-real-calls" in capsys.readouterr().out and not (tmp_path / "o").exists()
    assert DE.main(["--claude", "--confirm-real-calls", "--runs", "1", "--out", str(tmp_path / "o")]) == 2          # 키가 없으면 멈춘다(.env 는 읽지 않는다)
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().out and not (tmp_path / "o").exists()
    assert "96~288" in DE.plan_text(32, 3) and DE.main(["--tally", "x.csv"]) == 2                                      # 예상 호출 수 안내 · --key 없는 집계는 오류


def test_tool_does_not_read_env_or_use_a_database():
    src = (ROOT / "tools" / "decision_eval.py").read_text(encoding="utf-8")
    assert "load_env" not in src and "psycopg" not in src and "import dotenv" not in src and "/postgres" not in src
