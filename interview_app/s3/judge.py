"""S3 judge (S3 종합 평가 TRD v0.2 4장, 8장): 입력 조립 → 외부 API 호출 → 형식 검사 → verify → 보고서 칸.

- LLM이 글을 쓰는 것은 judge뿐이고 숫자는 쓰지 않는다. 호출 상한: 최초 1 + 형식 재요청 1 + verify 재요청 1 = 최대 judge_max_calls(설정)회(재시도 제외).
- 입력 조립 함수는 tier 1·2 본문이 들어가면 assert로 멈추고, 외부 전송 직전 프롬프트 전체에 banned 낱말(이름·학교·회사·연락처, tier 1·2 forbid)이 남았는지 라우터가 다시 본다.
  tier 1·2 근거는 문서 ID만 넘긴다. 방어 검사를 통과하지 못한 꼬리 문항은 '기밀 포함으로 제외'로 표시하고 점수·주제·깊이만 넘긴다.
- 감정 표(interview_affect*)는 읽지 않는다. 감정 값을 바꿔도 input_hash가 같다(테스트).
- LLM 실패는 보고서를 '지연'(수치·문항표·확인 필요만, 결론 NULL)으로 남긴다. 401·403만 멈춘다.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from interview_app.config import Settings
from interview_app.llm.providers import AuthError, LLMError
from interview_app.llm.router import LLMRouter, parse_json
from interview_app.s3.load import S3Input
from interview_app.s3.schemas import FinalJudge
from interview_app.s3.verify import VerifyCtx, VerifyResult, retry_prompt, verify

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "judge_v1.md"
PROMPT_VERSION = "judge_v1"
TAIL_KINDS = ("f1", "f2")
KIND_NAME = {"q1": "1번 이력서 확인", "q2": "2번 인재상", "main": "본 질문", "retry": "재질문", "f1": "꼬리 1", "f2": "꼬리 2", "supp": "보충 질문"}


class ConfidentialInPrompt(AssertionError):
    """tier 1·2 본문이 judge 프롬프트에 들어갔다 → 보내지 않고 멈춘다."""


@dataclass
class JudgeInput:
    prompt: str
    ctx: VerifyCtx
    banned: list[str]
    input_hash: str
    excluded: list[dict] = field(default_factory=list)       # 방어 검사를 통과하지 못해 점수만 넘긴 꼬리 문항


@dataclass
class JudgeOutcome:
    status: str                                             # ok | delayed
    judge: FinalJudge | None
    result: VerifyResult | None
    calls: list[dict]
    flags: list[str]
    conclusion: str | None = None                           # recommend | extra_interview | not_recommend | hold | None
    reason: str | None = None
    auto_hold: bool = False


def _sentences(text: str, min_len: int) -> list[str]:
    return [s.strip() for s in re.split(r"[.\n]+", text or "") if len(s.strip()) >= min_len]


def assert_no_confidential(prompt: str, bodies: list[str], settings: Settings) -> None:
    """tier 1·2 청크 본문의 문장이 프롬프트에 그대로 있으면 멈춘다 (문서 ID만 넘기는 규칙)."""
    n = settings.get("final.confidential_min_chars")
    for b in bodies:
        for s in _sentences(b, n):
            if s in prompt:
                raise ConfidentialInPrompt(f"tier 1·2 본문 문장이 judge 입력에 들어 있습니다: {s[:30]}…")


def _fmt_turn(t: dict, tail_ok: bool) -> str:
    head = f"[문항 {t['item']}] {KIND_NAME[t['kind']]}" + (f" · 주제 {t['topic']}" if t.get("topic") else "") \
        + (f" · 난이도 {t['band']}" if t.get("band") else "") + (f" · 깊이 {t['depth']}" if t.get("depth") is not None else "")
    if not tail_ok:
        return f"{head}\n(꼬리 {t['item']}번: 기밀 포함으로 제외 — 질문·답변·의견 문장은 넘기지 않음) 점수 {t['total']}"
    lines = [head]
    if t.get("situation"):
        lines.append(f"상황: {t['situation']}")
    lines += [f"질문: {t['question']}", f"답변: {t['answer'] or '(무응답)'}"]
    if t["track"] == "tech":
        pts = t.get("points") or {}
        lines.append(f"점수(코드): {t['total']} {json.dumps(t['scores'], ensure_ascii=False) if t['scores'] else ''}".strip())
        good = [p["point"] for p in (pts.get("strengths") or []) if p.get("judge_ok")]
        bad = [p["point"] for p in (pts.get("weaknesses") or []) if p.get("judge_ok")]
        if good:
            lines.append("AI 평가 잘한 점: " + " / ".join(good))
        if bad:
            lines.append("AI 평가 부족한 점: " + " / ".join(bad))
    else:
        lines.append(f"면접관 의견: {t['opinion']} (일치 여부 {t['consistency']}) 확인할 점: {t['follow_check']}")
    return "\n".join(lines)


def _json(x) -> str:
    return json.dumps(x, ensure_ascii=False, default=str)


def build_input(inp: S3Input, settings: Settings, checks: list[dict], algo_keys: set[str], tier12_bodies: list[str]) -> JudgeInput:
    banned = list(inp.resume["banned"])
    excluded, turn_blocks, forbid_all = [], [], set()
    for t in inp.turns:
        forbid = t["forbid"]
        forbid_all |= set(forbid)
        confidential = t["min_tier"] <= 2
        ok = True
        if confidential and t["track"] == "tech":
            texts = [t["question"], t["answer"] or ""] + [p["point"] for k in ("strengths", "weaknesses") for p in ((t.get("points") or {}).get(k) or [])]
            guard_bad = bool(((t["checks"] or {}).get("guard") or {}).get("ok") is False)
            ok = not guard_bad and not any(w and w in x for w in forbid for x in texts)
            if not ok:
                excluded.append({"item": t["item"], "kind": t["kind"]})
        turn_blocks.append(_fmt_turn(t, ok))
    banned += sorted(forbid_all)
    scr = inp.screening
    screening = "기록 없음" if not scr else (f"AI 의견(참고): {scr['conclusion_display'] or '빈칸'} — {scr['conclusion_reason'] or ''}\n종합 의견: {scr['overall'] or ''}\n"
                                              f"수상·자격 의견: {_json(scr['award_cert_opinion'])}\n업무 가능성: {_json(scr['project_fit'])}\n"
                                              f"담당관 1차 결정: {scr['decision']}\n하드 필터 비고: {', '.join(scr['filter_notes']) or '없음'}\n"
                                              f"요건 라벨: {_json(scr['labels'])}")
    c = inp.coding
    if c is None:
        coding = "기록 없음"
    else:
        slots = []
        for n, s in sorted(c["slots"].items()):
            slots.append(f"- 코딩 {n}번: 알고리즘 유형 키 {s['algo_type']} · 통과율 {s['partial']} · 품질 {_json(s['quality'])} · 리뷰 {_json(s['rubric'])} · 설명-코드 일치 의견 {s['explain']}")
        coding = (f"3번 등급 {c['grade']}(기본 {c['base_grade']}), 3번 환산 점수 {c['q3_scaled']}, 1번 {c['q1']}, 2번 {c['q2']}\n" + "\n".join(slots)
                  + f"\n약점 요약: {_json(c['weakness_summary'])}\ncritic: {c['critic_reason']}")
    h = inp.handoff
    handoff = "없음" if not h else f"결핍 가치 {h['weak_value'] or '없음'}({h['weak_basis'] or '-'}), 확인 필요 목록: {_json(h['check_in_list'])}"
    talent = "\n".join(f"- {t['talent_id']} {t['name']}: {t['text'][:400]}" for t in inp.talent) or "(없음)"
    r, g = inp.result or {}, inp.gate
    scores = (f"화상 기술 점수 {r.get('tech_score')} (S2 추천(상세): {r.get('recommendation')}, 확정 아님: {bool(r.get('provisional'))})\n"
              f"추천 기준 통과(gate_pass): {g['pass']} — 코딩 3번 기준 {g['coding_min']}, 화상 기준 {g['tech_min']}")
    gate_ok = g["pass"] and not (inp.result or {}).get("provisional")
    gate_note = "" if gate_ok else "※ 추천 기준 점수를 통과하지 못했거나 점수가 확정이 아닙니다. conclusion은 recommend를 고르지 않습니다."
    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    fill = {"gate_note": gate_note, "screening": screening, "resume": inp.resume["text"] or "(없음)", "handoff": handoff,
            "algo_keys": ", ".join(sorted(algo_keys)), "coding": coding, "turns": "\n\n".join(turn_blocks), "talent": talent,
            "scores": scores, "checks": "\n".join(f"- {x['text']}" for x in checks) or "(없음)"}
    for k, v in fill.items():
        prompt = prompt.replace("{{" + k + "}}", v)
    assert "{{" not in prompt, "채우지 않은 자리가 있습니다"
    assert_no_confidential(prompt, tier12_bodies, settings)
    ctx = VerifyCtx(turn_answers={t["item"]: t["answer"] or "" for t in inp.turns}, tail_items={t["item"] for t in inp.turns if t["kind"] in TAIL_KINDS},
                    coding_slots=set(((c or {}).get("slots") or {}).keys()),
                    screening_ids={x["requirement_id"] for x in (scr or {}).get("labels", [])},
                    resume_skill_ids={str(x["ref_id"]) for x in inp.resume["rows"] if x["src"] == "resume_skill"},
                    resume_essay_ids={x["ref_id"] for x in inp.resume["rows"] if x["src"] == "resume_essay"},
                    resume_text=inp.resume["text"], talent_ids={t["talent_id"] for t in inp.talent}, algo_keys=algo_keys,
                    forbid_words=sorted(forbid_all) + list(settings.get("affect.banned_words")), gate_pass=gate_ok)
    return JudgeInput(prompt, ctx, banned, hashlib.sha256(prompt.encode("utf-8")).hexdigest(), excluded)


def _parse(text: str) -> tuple[FinalJudge | None, str]:
    data = parse_json(text)
    if data is None:
        return None, "JSON이 아님"
    try:
        return FinalJudge.model_validate(data), ""
    except ValidationError as e:
        return None, "스키마 불일치: " + "; ".join(f"{'.'.join(map(str, x['loc']))}:{x['type']}" for x in e.errors()[:4])


def run_judge(router: LLMRouter, settings: Settings, ji: JudgeInput, *, consent_overseas: bool = True) -> JudgeOutcome:
    """호출 ≤ judge_max_calls: 최초 → (형식 오류면) 형식 재요청 → verify(final=False) 재요청 대상이면 1회 → verify(final=True)."""
    cap = settings.get("final.judge_max_calls")
    calls: list[dict] = []
    flags: list[str] = []
    max_tokens, profile = settings.get("screening.max_tokens.eval"), "eval"

    def ask(extra: str = "") -> FinalJudge | None:
        attempt = len(calls) + 1
        prompt = ji.prompt + (("\n\n## 이전 출력의 문제 (고쳐서 JSON만 다시 출력)\n" + extra) if extra else "")
        rec = {"attempt": attempt, "input_hash": ji.input_hash if not extra else hashlib.sha256(prompt.encode()).hexdigest(), "fail_reason": None}
        try:
            text = router.call(prompt, (3,), node="judge", consent_overseas=consent_overseas, banned_words=ji.banned,
                               max_tokens=max_tokens, profile=profile)
        except AuthError:
            raise
        except LLMError as e:
            rec["fail_reason"] = str(e)[:200]
            calls.append(rec)
            return None
        a = router.audit[-1]
        rec.update({"provider": a.provider, "model": a.model, "min_tier": 3})
        j, why = _parse(text)
        rec["fail_reason"] = why or None
        calls.append(rec)
        ask.last_error = why
        return j

    ask.last_error = ""
    j = ask()
    if j is None and calls[-1]["fail_reason"] and "provider" not in calls[-1]:       # 호출 자체 실패(재시도 소진) → 보고서 지연
        return JudgeOutcome("delayed", None, None, calls, ["judge_failed"])
    if j is None and len(calls) < cap:                                                # 형식 재요청 1회
        j = ask("출력이 형식에 맞지 않았습니다: " + ask.last_error)
    if j is None:
        return JudgeOutcome("delayed", None, None, calls, ["judge_failed:format"])
    res = verify(j, ji.ctx, final=False)
    if res.needs_retry and len(calls) < cap:                                         # verify 재요청 1회 (모두 합쳐)
        j2 = ask(retry_prompt(res.retry))
        if j2 is not None:
            j = j2
            flags.append("verify_retry")
    res = verify(j, ji.ctx, final=True)
    conclusion, reason, auto = _conclusion(res)
    return JudgeOutcome("ok", res.judge, res, calls, flags, conclusion, reason, auto)


def _conclusion(res: VerifyResult) -> tuple[str | None, str | None, bool]:
    if res.conclusion_null:
        return None, None, False
    if res.hold_reason:
        return "hold", f"자동 보류: {res.hold_reason}", True
    return res.judge.conclusion, res.judge.conclusion_reason, False
