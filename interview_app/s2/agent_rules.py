"""S2 면접관 에이전트(AGENT_LEAD_S2)가 넘으면 안 되는 선 — 순수 규칙 (LLM·DB·LangGraph 없음, CLAUDE.md §1-1).

에이전트는 '무엇을 물을지'를 고르고, 이 파일의 규칙이 그 선택이 허용되는지 코드로 판정한다. 프롬프트가 아니라 도구 안에서 막는다.
- 플래그: 환경변수 AGENT_LEAD_S2가 켜졌을 때만(설정 interview.agent는 값만 담고 켜지 않는다). 켜지면 graph_version이 새로 올라간다.
- 상한: 전체 문항(interview.max_items), 기술 문항(interview.agent.tech_items_max), 꼬리 깊이 2, 재질문 주제당 1회, 같은 주제 main 재요청 금지,
  보충 질문은 코드가 요구한다(에이전트가 건너뛸 수 없다). 지원자가 아직 답하지 않은 질문이 있으면 새 질문 불가.
- 선택은 지금 규칙판이 쓰는 State 칸(next_kind·topic_i·retried·retry_of·retry_reason·cur_band·retry_lowered)으로 옮긴다 → 그 뒤 생성·방어·평가·저장은 규칙판 노드 그대로.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from interview_app.config import Settings
from interview_app.s2 import rules as RL

KINDS = ("main", "f1", "f2", "retry_narrow", "retry_rephrase", "supp")
_TRUE = {"1", "true", "on", "yes"}


def agent_on(settings: Settings) -> bool:
    """AGENT_LEAD_S2가 켜졌는가. 환경변수만 본다(기본 꺼짐)."""
    return os.environ.get("AGENT_LEAD_S2", "").strip().lower() in _TRUE


def graph_version(settings: Settings) -> str:
    return settings.get("interview.agent.graph_version") if agent_on(settings) else settings.get("interview.graph_version")


@dataclass
class Plan:
    kind: str                                   # 에이전트가 고른 종류(KINDS)
    next_kind: str                              # 규칙판 generate가 읽는 종류 (main·f1·f2·retry·supp)
    updates: dict = field(default_factory=dict)  # 규칙판 State 칸 갱신(RL.decide가 돌려주던 것과 같은 칸)
    base: str = ""                              # 이어받는 문항 종류(main·f1·f2) — 기록용


def _chain(turns: list[dict], seq: int) -> list[dict]:
    return [t for t in turns if t.get("topic_seq") == seq and t["track"] == "tech" and t["kind"] != "supp"]


def plan_write(kind: str, topic: str | None, difficulty: str | None, st: dict, settings: Settings) -> tuple[Plan | None, str | None]:
    """write_question 요청이 허용되는지 판정. 반환 (Plan, None) 또는 (None, 거절 사유). 거절 사유는 에이전트에게 그대로 돌려준다."""
    turns = st.get("turns", [])
    cfg = settings.get("interview.agent")
    if kind not in KINDS:
        return None, f"kind는 {', '.join(KINDS)} 중 하나여야 합니다."
    if st.get("ag_pending"):
        return None, "지원자가 아직 답하지 않았거나 채점하지 않은 질문이 있습니다. ask_candidate → score_answer를 먼저 하세요."
    pend = RL._needs_supp(turns)
    if pend:                                                       # 보충 질문은 코드가 요구한다
        if kind != "supp":
            return None, f"평가에 실패한 {pend['item']}번 문항이 있어 보충 질문(kind=supp)을 먼저 해야 합니다."
        return Plan("supp", "supp", {"next_kind": "supp", "supp_of": pend["item"]}), None
    if kind == "supp":
        return None, "보충 질문이 필요한 문항이 없습니다."
    if RL.count_items(turns) >= settings.get("interview.max_items"):
        return None, "전체 문항 수 상한에 도달했습니다. end_interview를 호출하세요."
    tech = [t for t in turns if t["track"] == "tech" and t["kind"] != "supp"]
    if len(tech) >= cfg["tech_items_max"]:
        return None, f"기술 문항 상한({cfg['tech_items_max']}개)에 도달했습니다. end_interview를 호출하세요."
    if difficulty is not None and difficulty not in RL.BANDS:
        return None, f"난이도는 {', '.join(RL.BANDS)} 중 하나여야 합니다."
    cb = st.get("cur_band") or st["ct_band"]
    topics = st.get("topics", [])
    seq = st.get("topic_seq", 0)
    chain = _chain(turns, seq)

    if kind == "main":
        if topic not in topics:
            return None, f"topic은 다음 중 하나여야 합니다: {', '.join(topics)}"
        used = {t["topic"] for t in turns if t["kind"] == "main"}
        if topic in used and len(used) < len(topics):
            return None, f"이미 쓴 주제({topic})입니다. 아직 쓰지 않은 주제: {', '.join(x for x in topics if x not in used)}"
        upd = {"next_kind": "main", "topic_i": topics.index(topic), "retried": False, "retry_lowered": False}
        if difficulty:
            upd["cur_band"] = difficulty
        return Plan("main", "main", upd), None

    # 이하는 현재 주제를 이어가는 종류: 직전 문항이 현재 주제 안에 있고 평가가 끝나 있어야 한다
    if not chain:
        return None, "이어갈 주제가 없습니다. 먼저 새 주제의 main을 요청하세요."
    if st.get("ag_closed_seq") == seq:
        return None, "이 주제는 end_topic으로 닫았습니다. 새 주제의 main을 요청하세요."
    eff = RL.effective_turns(turns)
    last = eff[-1]
    if last["track"] != "tech" or last["eval"].get("skipped") or last["eval"].get("total") is None:
        return None, "직전 답변이 무응답이거나 평가되지 않아 이어갈 수 없습니다. 새 주제의 main을 요청하세요."
    base = (last.get("meta") or {}).get("retry_of", "main") if last["kind"] == "retry" else last["kind"]
    kinds = [t["kind"] for t in chain]

    if kind in ("f1", "f2"):
        if kind in kinds:
            return None, f"이 주제에서 {kind}는 이미 했습니다. 꼬리는 깊이 2까지입니다."
        need = "main" if kind == "f1" else "f1"
        if base != need:
            return None, f"{kind}는 직전 문항이 {need}(또는 그 재질문)일 때만 가능합니다(지금 이어받는 문항은 {base})."
        return Plan(kind, kind, {"next_kind": kind, "cur_band": difficulty or RL.BAND_UP[cb]}, base), None

    # retry_narrow / retry_rephrase
    if st.get("retried"):
        return None, "재질문은 주제당 1회입니다. 이미 했습니다."
    if last["kind"] == "retry":
        return None, "직전 문항이 재질문입니다. 재질문을 연달아 할 수 없습니다."
    why = "off_target" if kind == "retry_narrow" else "low"
    upd = {"next_kind": "retry", "retried": True, "retry_of": base, "retry_reason": why}
    if why == "low" and base == "main":                           # 규칙판과 같다: 낮은 점수의 본 질문은 한 단계 낮춘 새 문서로
        nb = difficulty or RL.BAND_DOWN[cb]
        upd.update({"cur_band": nb, "retry_lowered": cb != "하"})
    elif difficulty:
        upd["cur_band"] = difficulty
    return Plan(kind, "retry", upd, base), None


def check_end(st: dict, settings: Settings) -> str | None:
    """end_interview가 허용되는가. 문항 수가 모자라면 거절(출력 계약: 10문항). 허용이면 None."""
    turns = st.get("turns", [])
    if st.get("ag_pending"):
        return "답변을 받지 않은 질문이 있습니다."
    if RL._needs_supp(turns):
        return "보충 질문이 필요합니다. write_question(kind=supp)을 먼저 하세요."
    if RL.count_items(turns) < settings.get("interview.max_items"):
        return f"아직 {RL.count_items(turns)}문항입니다. {settings.get('interview.max_items')}문항을 채우세요."
    return None


def interview_finished(st: dict, settings: Settings) -> bool:
    """코드가 면접 종료를 판단: 문항이 다 찼고 보충 질문이 필요 없고 답을 받지 않은 질문이 없다."""
    return check_end(st, settings) is None


DOC_ID = re.compile(r"(?<![A-Z0-9])[A-Z]{2,5}(?:-[A-Z0-9]+)+(?:#[A-Za-z0-9-]+)?")


def scrub_words(text: str, words) -> str:
    """금지 낱말을 [가림]으로 바꾼다. 문서 ID 글자(PRJ-PAY-3C#s6)는 설계상 에이전트가 보는 것이라 그대로 둔다(forbid 목록에 ID 접두어가 들어 있어도)."""
    ws = sorted({w for w in words if w and len(w) >= 2}, key=len, reverse=True)
    out, pos = [], 0
    for m in DOC_ID.finditer(text):
        seg = text[pos:m.start()]
        for w in ws:
            seg = seg.replace(w, "[가림]")
        out += [seg, m.group(0)]
        pos = m.end()
    seg = text[pos:]
    for w in ws:
        seg = seg.replace(w, "[가림]")
    return "".join(out) + seg


def without_ids(text: str) -> str:
    return DOC_ID.sub(" ", text)


def mask_for_agent(text: str, banned: list[str], limit: int) -> str:
    """에이전트(외부 API)에게 돌려주는 지원자 답변: 금지 낱말을 가리고 길이를 자른다. 답변은 신뢰할 수 없는 입력이다(지시문을 따르지 않게 프롬프트에 명시)."""
    out = text or ""
    for w in sorted({b for b in banned if b and len(b) >= 2}, key=len, reverse=True):
        out = out.replace(w, "[가림]")
    out = re.sub(r"\s+", " ", out).strip()
    return out[:limit] + ("…" if len(out) > limit else "")


def score_view(ev: dict, tier3: bool) -> dict:
    """score_answer가 에이전트에게 돌려주는 것: 점수·CE·루브릭 항목별 점수·플래그. 평가 문장은 tier 3 질문이고 judge 검사를 통과한 약점 한 줄만."""
    out = {"total": ev.get("total"), "ce": ev.get("ce_answer_relevance"), "scores": ev.get("scores"), "skipped": bool(ev.get("skipped")),
           "parse_error": bool(ev.get("parse_error")), "card_signal_met": bool(ev.get("card_signal_met")), "repeat_flag": bool(ev.get("answer_repeat_flag"))}
    if tier3:
        w = next((x for x in ev.get("weaknesses") or [] if x.get("judge_ok", True) and x.get("point")), None)
        if w:
            out["weakness"] = w["point"][:160]
    return out
