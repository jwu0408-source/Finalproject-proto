"""S3 verify (코드, S3 종합 평가 TRD v0.2 4.3·4.4·8장). judge 출력을 규칙 V1~V10으로 검사해 항목을 버리거나 재요청·보류를 정한다.

재요청은 모두 합쳐 1회다. 흐름은 judge 노드가 정한다:
  verify(final=False) → 재요청 대상 규칙(V3·V4·V5·V6·V7·V8)이 있으면 이유를 붙여 1회 다시 요청 → verify(final=True)
  final=True에서 아직 걸리면: V3·V4·V6·V8은 그 항목을 버리고, V5·V7은 결론만 hold(자동 보류), V10은 재요청 없이 결론만 hold('점수 기준 미충족').
항상 즉시 처리(재요청 없음): V1(quote가 그 문항 답변 원문에 없음 → 그 항목 버림), V2(refs id가 그 지원 건 기록에 없음·talent_id 목록 밖 → 그 항목 버림),
V9(이력서 대조 quote가 가린 글에 없음 → 그 대조 문구만 버림: resume_match를 '해당 없음'으로).
버려서 강점·약점이 모두 비면 결론은 NULL이고 보고서는 수치와 문항표만으로 나간다.
숫자·기준값은 코드에 적지 않는다: 재요청 횟수는 설정(final.judge_max_calls), gate는 DB 값을 호출하는 쪽이 gate_pass로 넘긴다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from interview_app.s3.schemas import FinalJudge, Point, Ref
from interview_app.s2.lab.text import norm_ws, quote_in

RETRY_RULES = ("V3", "V4", "V5", "V6", "V7", "V8")
BAD_NUMBERS = re.compile(r"\d|점수|등급|합격|불합격|탈락")                  # V3: 글 칸에 숫자·점수·등급·합불 낱말 없음
RECOMMEND_WORDS = re.compile(r"추천")                                       # V3: 추천 낱말은 conclusion에만
VERDICT_WORDS = re.compile(r"정확(?:하|했|한)|틀렸|틀린|맞(?:다|았|는)|옳(?:다|았)|오답|정답")   # V4: 꼬리 문항에 대한 정답 판단
PROBLEM_NO = re.compile(r"[123]\s*번|문제\s*[123]")                         # V8: 코딩 근거 항목에 문제 번호
HEAD = re.compile(r"^\[(?:resume_skill|resume_essay):[^\]]*\]\s*", re.M)    # V9: 가린 글의 머리 제외


@dataclass
class VerifyCtx:
    turn_answers: dict[int, str]                    # 화상 item → 답변 원문
    tail_items: set[int]                            # 꼬리(f1·f2) 문항 item (V4)
    coding_slots: set[int]                          # 이 지원 건에 배정된 코딩 문항 번호
    screening_ids: set[str]                         # 1차 요건 ID
    resume_skill_ids: set[str]
    resume_essay_ids: set[str]                      # {'기술수행경험'}
    resume_text: str                                # judge에 넣은 가린 글 (V9 대조 대상)
    talent_ids: set[str]                            # TAL-02 항목 ID 목록
    algo_keys: set[str]                             # algo_type 키 목록
    forbid_words: list[str] = field(default_factory=list)   # V6: tier 1·2 forbid + 감정 낱말
    gate_pass: bool = False                         # V10 (DB v_final_ranking.gate_pass)


@dataclass
class VerifyResult:
    judge: FinalJudge
    dropped: list[dict] = field(default_factory=list)      # [{"rule", "section", "index", "why"}]
    retry: dict[str, list[str]] = field(default_factory=dict)   # {"V3": ["tech_strengths[0]"...]}  (재요청 대상, final=False일 때만 채움)
    hold_reason: str | None = None
    conclusion_null: bool = False

    @property
    def needs_retry(self) -> bool:
        return bool(self.retry)


def _texts(p) -> list[str]:
    return [p.text]


def _ref_ok(r: Ref, ctx: VerifyCtx) -> bool:
    if r.src == "turn":
        return r.id.isdigit() and int(r.id) in ctx.turn_answers
    if r.src == "coding":
        return r.id.isdigit() and int(r.id) in ctx.coding_slots
    if r.src == "screening":
        return r.id in ctx.screening_ids
    if r.src == "resume_skill":
        return r.id in ctx.resume_skill_ids
    if r.src == "resume_essay":
        return r.id in ctx.resume_essay_ids
    return False


def _v1(refs: list[Ref], ctx: VerifyCtx) -> bool:
    """turn 근거의 quote는 그 문항 답변 원문에 있어야 한다."""
    return all(quote_in(r.quote, ctx.turn_answers.get(int(r.id), "")) for r in refs if r.src == "turn" and r.quote and r.id.isdigit())


def _v9_fix(p: Point, ctx: VerifyCtx) -> bool:
    """이력서 대조(일치·이력서보다 낮음)는 이력서 quote가 1개 이상, 가린 글에 있어야 한다. 아니면 그 대조 문구만 버린다(True=버렸음)."""
    if p.resume_match not in ("일치", "이력서보다 낮음"):
        return False
    text = norm_ws(HEAD.sub("", ctx.resume_text))
    qs = [r.quote for r in p.refs if r.src in ("resume_skill", "resume_essay") and r.quote]
    if qs and any(norm_ws(HEAD.sub("", q)).strip("\"'“”‘’ .") in text for q in qs if q):
        return False
    p.resume_match = "해당 없음"
    return True


def _bad_text(t: str, ctx: VerifyCtx, *, conclusion: bool = False) -> list[str]:
    out = []
    if BAD_NUMBERS.search(t):
        out.append("V3")
    if not conclusion and RECOMMEND_WORDS.search(t):
        out.append("V3")
    if any(w and w in t for w in ctx.forbid_words):
        out.append("V6")
    return out


def verify(judge: FinalJudge, ctx: VerifyCtx, *, final: bool) -> VerifyResult:
    j = judge.model_copy(deep=True)
    dropped: list[dict] = []
    retry: dict[str, list[str]] = {}

    def drop(rule, section, i, why):
        dropped.append({"rule": rule, "section": section, "index": i, "why": why})

    def flag(rule, where):
        retry.setdefault(rule, []).append(where)

    # ---- 항목별 검사
    def check_points(section: str, items: list[Point]) -> list[Point]:
        kept = []
        for i, p in enumerate(items):
            where = f"{section}[{i}]"
            if not all(_ref_ok(r, ctx) for r in p.refs):
                drop("V2", section, i, "근거 id가 이 지원 건 기록에 없음")
                continue
            if not _v1(p.refs, ctx):
                drop("V1", section, i, "quote가 그 문항 답변 원문에 없음")
                continue
            if _v9_fix(p, ctx):
                drop("V9", section, i, "이력서 대조 문구만 버림")           # 항목은 남김
            bad = _bad_text(p.text, ctx)
            if any(r.src == "turn" and r.id.isdigit() and int(r.id) in ctx.tail_items for r in p.refs) and VERDICT_WORDS.search(p.text):
                bad.append("V4")
            coding = any(r.src == "coding" for r in p.refs)
            if coding and (PROBLEM_NO.search(p.text) or not p.algo_types or any(a not in ctx.algo_keys for a in p.algo_types)):
                bad.append("V8")
            if bad:
                if not final:
                    for rule in dict.fromkeys(bad):
                        flag(rule, where)
                    kept.append(p)
                else:
                    for rule in dict.fromkeys(bad):
                        drop(rule, section, i, "재요청 뒤에도 걸려 그 항목을 버림")
                    continue
            else:
                kept.append(p)
        return kept

    j.tech_strengths = check_points("tech_strengths", j.tech_strengths)
    j.tech_weaknesses = check_points("tech_weaknesses", j.tech_weaknesses)
    j.contradictions = check_points("contradictions", j.contradictions)

    kept_t = []
    for i, t in enumerate(j.nontech):
        if t.talent_id not in ctx.talent_ids or not all(_ref_ok(r, ctx) for r in t.refs):
            drop("V2", "nontech", i, "talent_id가 TAL-02 목록 밖이거나 근거 id가 기록에 없음")
            continue
        if not _v1(t.refs, ctx):
            drop("V1", "nontech", i, "quote가 그 문항 답변 원문에 없음")
            continue
        bad = _bad_text(t.text, ctx)
        if t.label in ("드러남", "일부") and not t.refs:
            bad.append("V5")                                                 # 드러남·일부는 근거 1개 이상 (FR-42)
        if bad:
            if not final:
                for rule in dict.fromkeys(bad):
                    flag(rule, f"nontech[{i}]")
                kept_t.append(t)
            else:
                for rule in dict.fromkeys(bad):
                    drop(rule, "nontech", i, "재요청 뒤에도 걸려 그 항목을 버림")
        else:
            kept_t.append(t)
    j.nontech = kept_t

    # ---- 글 칸 (overall·conclusion_reason·followup) 의 V3·V6
    for name, text, conc in (("overall", j.overall, False), ("conclusion_reason", j.conclusion_reason, True)):
        bad = _bad_text(text, ctx, conclusion=conc)
        if bad and not final:
            for rule in dict.fromkeys(bad):
                flag(rule, name)
        elif bad:
            for rule in dict.fromkeys(bad):
                drop(rule, name, 0, "재요청 뒤에도 걸림")
            if name == "overall":
                j.overall = ""
    for i, q in enumerate(list(j.followup_questions)):
        bad = [r for r in _bad_text(q, ctx) if r == "V6"]
        if bad and not final:
            flag("V6", f"followup_questions[{i}]")
        elif bad:
            drop("V6", "followup_questions", i, "재요청 뒤에도 걸려 그 질문을 버림")
            j.followup_questions.remove(q)

    # ---- 결론 (V2 근거 id, V5, V7, V10)
    if not all(_ref_ok(r, ctx) for r in j.conclusion_refs) or not _v1(j.conclusion_refs, ctx):
        j.conclusion_refs = [r for r in j.conclusion_refs if _ref_ok(r, ctx) and _v1([r], ctx)]
        drop("V2", "conclusion_refs", 0, "기록에 없는 근거를 뺌")

    result = VerifyResult(judge=j, dropped=dropped, retry=retry)
    if not j.tech_strengths and not j.tech_weaknesses:                       # 강점·약점이 모두 비면 결론 NULL
        result.conclusion_null = True
        return result

    def refs_in(points_or_talent) -> set[tuple[str, str]]:
        return {(r.src, r.id) for x in points_or_talent for r in x.refs}

    pro = refs_in(j.tech_strengths) | refs_in([t for t in j.nontech if t.label == "드러남"])
    con = refs_in(j.tech_weaknesses) | refs_in([t for t in j.nontech if t.label == "근거 없음"])
    allowed = {"recommend": pro, "not_recommend": con}.get(j.conclusion)
    v5_bad = len(j.conclusion_refs) < 2 or (allowed is not None and any((r.src, r.id) not in allowed for r in j.conclusion_refs))
    v7_bad = j.conclusion == "extra_interview" and not (2 <= len(j.followup_questions) <= 3)
    if v5_bad or v7_bad:
        if not final:
            if v5_bad:
                retry.setdefault("V5", []).append("conclusion")
            if v7_bad:
                retry.setdefault("V7", []).append("followup_questions")
        else:
            result.hold_reason = "결론 근거 검사 실패" if v5_bad else "추가 면접 확인 질문 개수 검사 실패"
            drop("V5" if v5_bad else "V7", "conclusion", 0, "재요청 뒤에도 걸려 결론만 자동 보류")
    if j.conclusion == "recommend" and not ctx.gate_pass and result.hold_reason is None:
        result.hold_reason = "점수 기준 미충족"                                # V10: 재요청 없이 결론만 hold
        drop("V10", "conclusion", 0, "recommend인데 gate_pass가 아님")
    return result


def retry_prompt(retry: dict[str, list[str]]) -> str:
    """재요청에 붙이는 이유 (규칙 이름과 걸린 자리만. 지원자 글은 담지 않는다)."""
    names = {"V3": "글 칸에 숫자·점수·등급·합불 낱말이 있거나 conclusion 밖에 '추천'이 있음", "V4": "꼬리 문항에 대한 정답 판단(정확하다·틀렸다)이 있음",
             "V5": "결론 근거가 2개 미만이거나 결론과 맞지 않는 근거를 씀", "V6": "금지어가 들어 있음",
             "V7": "추가 면접인데 확인 질문이 2~3개가 아님", "V8": "코딩 근거 항목에 문제 번호가 있거나 algo_types가 없거나 목록 밖임"}
    return "\n".join(f"- {names[r]} ({', '.join(where[:4])})" for r, where in retry.items())
