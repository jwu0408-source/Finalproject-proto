"""S2 화상 면접 순수 규칙: 기술 점수 100점(코드 계산)과 다음 문항 분기·난이도 이동 (RAG TRD 분기와 난이도·기술 점수 100점, 메인 TRD 3.7·3.9).

LLM·DB를 부르지 않는다. 분기 기준값·관련도 문턱·가중치 B·D·최대 경로 합계·문항 수·꼬리 깊이는 모두 config/settings.yaml `interview:`에서 읽는다.
원본: rag_lab/exp/interview.py의 tech_score_v2·decide (1109p)에 1109r 보충 질문(supp)을 더했다.

  기술 점수 = Σ(답변 점수 × B(난이도) × D(깊이)) ÷ 최대 경로 합계 × 100 (+ 카드 가산, 지금은 꺼짐)
  - 무응답·평가 실패는 0점. 보충 질문(supp)은 10문항에 세지 않고 원래 문항의 B·D를 이어받는다(대신한 원래 문항은 합계에서 빠지고 보충 질문의 평가가 그 자리).
  - 끝까지 평가하지 못한 문항이 있으면 provisional('확정 아님', DB 0033)이고 S3가 보류한다.
"""
from __future__ import annotations

from interview_app.config import Settings

BANDS = ("하", "중", "상")
BAND_UP = {"하": "중", "중": "상", "상": "상"}
BAND_DOWN = {"상": "중", "중": "하", "하": "하"}
KIND_NAME = {"q1": "1번 이력서 확인", "q2": "2번 인재상", "main": "본 질문", "retry": "재질문", "f1": "꼬리 1", "f2": "꼬리 2",
             "supp": "보충 질문"}
DEPTH_KEY = {"main": "main", "retry": "retry", "f1": "f1", "f2": "f2"}


def depth_key(turn: dict, by_item: dict[int, dict] | None = None) -> str:
    """D 가중치 칸. 재질문은 원래 문항(본 질문 또는 꼬리 1)의 깊이를 이어받고, 보충 질문은 원래 문항의 것을 이어받는다."""
    if turn["kind"] == "retry":
        return (turn.get("meta") or {}).get("retry_of", "main")
    if turn["kind"] == "supp" and by_item is not None:
        base = by_item.get((turn.get("meta") or {}).get("supp_of") or turn.get("supp_of"))
        return depth_key(base, by_item) if base else "main"
    return DEPTH_KEY[turn["kind"]]


def count_items(turns: list[dict]) -> int:
    """문항 수 = 보충 질문을 뺀 질문·답변 수 (10문항 규칙)."""
    return sum(1 for t in turns if t["kind"] != "supp")


def tech_slots(settings: Settings) -> int:
    return settings.get("interview.max_items") - 2           # 1·2번은 비기술(점수 없음)


def best_path_ref(settings: Settings) -> float:
    """최대 경로 합계: 모든 기술 문항을 상 난이도에서 본·꼬1·꼬2를 돌려 가장 깊게 간 경우의 가중치 합."""
    b = settings.get("interview.band_weight_B")["상"]
    d = settings.get("interview.depth_weight_D")
    order = (d["main"], d["f1"], d["f2"])
    return round(sum(b * order[i % 3] for i in range(tech_slots(settings))), 2)


def effective_turns(turns: list[dict]) -> list[dict]:
    """보충 질문이 평가를 이어받은 원래 문항을 하나로 합친다: 원래 문항 행 + eval = 보충 질문의 eval (보충 행은 목록에서 뺀다)."""
    supp = {(t.get("meta") or {}).get("supp_of") or t.get("supp_of"): t for t in turns if t["kind"] == "supp"}
    out = []
    for t in turns:
        if t["kind"] == "supp":
            continue
        s = supp.get(t["item"])
        out.append({**t, "eval": s["eval"], "supp_item": s["item"]} if s and s["eval"].get("total") is not None else dict(t))
    return out


def tech_score(turns: list[dict], settings: Settings) -> dict:
    """반환: score(0~100, 상한 100), base, card_bonus, ref, rows, provisional, unmeasured(끝내 평가하지 못한 문항 item 목록)."""
    wb, wd = settings.get("interview.band_weight_B"), settings.get("interview.depth_weight_D")
    cb = settings.get("interview.card_bonus")
    by_item = {t["item"]: t for t in turns}
    rows, num, bonus, unmeasured = [], 0.0, 0.0, []
    for t in effective_turns(turns):
        if t["track"] != "tech":
            continue
        dk = depth_key(t, by_item)
        band = t.get("band") or settings.get("interview.start_band_default")
        v = wb[band] * wd[dk]
        total = t["eval"].get("total")
        q = total or 0
        if total is None and not t["eval"].get("skipped"):        # 평가 실패(무응답 아님) = 미평가
            unmeasured.append(t["item"])
        card = bool(t["eval"].get("card_signal_met")) and cb["enabled"]
        num += q * v
        if card:
            bonus += cb["per_item"]
        rows.append({"item": t["item"], "kind": t["kind"], "band": band, "depth": dk, "v": round(v, 2), "q": q,
                     "qv": round(q * v, 1), "card_signal": card, "supp_item": t.get("supp_item")})
    ref = best_path_ref(settings)
    base = num / ref if ref else 0                                  # 100 × Σ(q·V) / (100 × ref)
    bonus = min(bonus, cb["max"])
    return {"score": round(min(100.0, base + bonus), 1), "base": round(base, 1), "card_bonus": bonus, "ref": ref, "rows": rows,
            "provisional": bool(unmeasured), "unmeasured": unmeasured,
            "weights": {"band": wb, "depth": wd}}


def decide(state: dict, turns: list[dict], settings: Settings) -> dict:
    """다음 문항을 정한다 (코드, 모델 호출 없음). 반환은 State에 합칠 값: next_kind(+ retry·난이도·주제 칸).

    q1 → q2 → 본 질문. 본 질문/꼬리 점수가 높은 기준 이상이고 답변이 질문과 관련(CE가 문턱 이상)이면 꼬리로 한 단계 깊게(난이도 한 단계 올림),
    관련 없으면 범위를 좁힌 재질문(off_target), 낮은 기준 미만이면 같은 주제 새 문서로 재질문(상·중은 난이도 한 단계 내림), 그 밖은 다른 주제.
    재질문은 이유와 상관없이 주제당 1회, 꼬리는 깊이 2까지. 평가 실패(보충 질문 대기)는 supp 요청으로 이어진다.
    """
    pass_cut, low_cut = settings.get("interview.branch.deep"), settings.get("interview.branch.low")
    ce_min = settings.get("interview.ce_relevance_min")
    total_items = settings.get("interview.max_items")
    by_item = {t["item"]: t for t in turns}
    if count_items(turns) >= total_items and not _needs_supp(turns):
        return {"next_kind": "end"}
    raw_last = turns[-1]
    new_topic = {"next_kind": "main", "topic_i": state["topic_i"] + (0 if raw_last["kind"] in ("q1", "q2") else 1), "retried": False}
    if raw_last["kind"] == "q1":
        return {"next_kind": "q2"}
    if raw_last["kind"] == "q2":
        return {**new_topic, "topic_i": 0}
    pending = _needs_supp(turns)
    if pending:                                                      # 평가 실패 → 보충 질문 (10문항에 세지 않음)
        return {"next_kind": "supp", "supp_of": pending["item"]}
    eff = effective_turns(turns)
    last = eff[-1]
    if last["eval"].get("skipped"):
        return new_topic
    if last["eval"].get("total") is None:                            # 보충 질문까지 실패 = 미평가 → 다른 주제 (S3가 보류)
        return new_topic
    k, s = last["kind"], last["eval"]["total"]
    base = (last.get("meta") or {}).get("retry_of", "main") if k == "retry" else k
    deeper = {"main": "f1", "f1": "f2"}.get(base)                    # 꼬리 2는 마지막 깊이
    ce = last["eval"].get("ce_answer_relevance")
    relevant = ce is None or ce >= ce_min                            # 관련도 모델이 꺼져 있으면 검사하지 않음
    retry_ok = not state.get("retried") and k != "retry"             # 재질문은 주제당 1회
    cb = state.get("cur_band") or state["ct_band"]
    if s >= pass_cut and deeper:
        if relevant:
            return {"next_kind": deeper, "cur_band": BAND_UP[cb]}
        if retry_ok:
            return {"next_kind": "retry", "retried": True, "retry_of": base, "retry_reason": "off_target"}
        return new_topic
    if k == "main" and s < low_cut and retry_ok:
        return {"next_kind": "retry", "retried": True, "retry_of": "main", "retry_reason": "low",
                "cur_band": BAND_DOWN[cb], "retry_lowered": cb != "하"}
    return new_topic


def _needs_supp(turns: list[dict]) -> dict | None:
    """평가에 실패했고(무응답 아님) 아직 보충 질문을 하지 않은 마지막 기술 문항."""
    done = {(t.get("meta") or {}).get("supp_of") or t.get("supp_of") for t in turns if t["kind"] == "supp"}
    for t in reversed(turns):
        if t["kind"] == "supp":
            return None                                              # 보충 질문 뒤에는 또 묻지 않는다(1회)
        if t["track"] == "tech":
            ev = t["eval"]
            if t["item"] not in done and not ev.get("skipped") and ev.get("total") is None and ev.get("parse_error"):
                return t
            return None
    return None
