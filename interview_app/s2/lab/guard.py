"""꼬리 질문 적합성 검사 (11-05 결정: NLI + 서브그래프 LLM. cross-encoder는 쓰지 않음).

검사 입력: 직전 답변 원문, 꼬리 질문, 꼬리 질문이 기대는 답변 문장(based_on), 질문이 깔고 있는 전제(premise, 평서문)
검사 순서 (mode="veto", 11-05 D 실측 후 기본값)
  1. 코드: based_on이 답변 원문에 있는가 (quote="strict" 그대로 / "fuzzy" 글자 조각 일정 비율 이상 / "off")
  2. NLI : P(답변 ⇒ 전제). 모순 확률 ≥ t_contra → 탈락 (거부권, LLM에게 넘기지 않음)
           함의 확률 ≥ t_entail → 통과
  3. LLM : 그 사이('애매')만 서브그래프 LLM이 판정 (적합 / 모순 / 무관)
mode="cascade"는 11-05 D에서 쓴 이전 순서(NLI가 '적합'이 아니면 모두 LLM이 최종 판정)로, 비교용으로만 남긴다.

build_guard_graph(): 면접 그래프 안에서 꼬리 질문마다 도는 LangGraph 서브그래프
  check ─ 통과 → done
        └ 실패 → (1회) revise: RAG 근거 문서를 참고해 LLM이 질문을 고침 → check
                 └ 또 실패 → pick: 두 후보 중 NLI 점수(함의 − 모순)가 높은 쪽 + "신뢰도 낮음" 코멘트
기준값 t_contra·t_entail은 아직 확정 전(자리값 0.5). LAB #4 D 재분석으로 정한다.
"""
import time
from typing import TypedDict
from interview_app.s2.lab.text import quote_in, norm_ws

LABEL_KEYS = {"entailment": ("entail",), "neutral": ("neutral",), "contradiction": ("contra",)}


class NLI:
    """premise ⇒ hypothesis 확률. 라벨 순서는 모델 config(id2label)에서 읽는다. mDeBERTa는 fp16 미지원 → fp32."""

    def __init__(self, name, device="cpu", labels=None):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        self.torch = torch
        self.device = ("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device
        self.tok = AutoTokenizer.from_pretrained(name)
        self.model = AutoModelForSequenceClassification.from_pretrained(name, dtype=torch.float32).to(self.device).eval()
        id2label = {int(k): str(v).lower() for k, v in self.model.config.id2label.items()}
        if labels:                                                   # 예: "entailment,neutral,contradiction"
            id2label = dict(enumerate(labels.split(",")))
        self.idx = {}
        for key, pats in LABEL_KEYS.items():
            hit = [i for i, l in id2label.items() if any(p in l for p in pats)]
            if len(hit) != 1:
                raise ValueError(f"NLI 라벨을 알 수 없습니다 {id2label}. 라벨 순서를 알려 주세요 (예: entailment,neutral,contradiction)")
            self.idx[key] = hit[0]
        self.name = name

    def probs(self, premise, hypotheses, batch=8):
        out = []
        for k in range(0, len(hypotheses), batch):
            hs = hypotheses[k:k + batch]
            enc = self.tok([premise] * len(hs), hs, truncation="only_first", max_length=512, padding=True, return_tensors="pt").to(self.device)
            with self.torch.no_grad():
                p = self.torch.softmax(self.model(**enc).logits.float(), dim=-1).cpu().numpy()
            out += [{key: float(row[i]) for key, i in self.idx.items()} for row in p]
        return out


def fuzzy_quote(quote, source, n=None, need=None):
    from interview_app.s2.lab.cfg import QUOTE_CHARS, QUOTE_RATIO
    n = QUOTE_CHARS if n is None else n
    need = QUOTE_RATIO if need is None else need
    """조사·어미·띄어쓰기·문장부호 차이를 허용하는 인용 확인: 인용문의 글자 n조각 중 일정 비율 이상이 원문에 있으면 통과 (어미 하나가 바뀌면 약 20%가 빠짐). 값은 설정 interview.quote_overlap."""
    strip = lambda s: "".join(ch for ch in norm_ws(s) if ch.isalnum())
    q, s = strip(quote), strip(source)
    if len(q) < n + 1:
        return False
    grams = {q[i:i + n] for i in range(len(q) - n + 1)}
    return sum(g in s for g in grams) / len(grams) >= need


def quote_ok(based_on, answer, quote="strict"):
    if quote == "off":
        return True
    if not based_on:
        return False
    return quote_in(based_on, answer) if quote == "strict" else fuzzy_quote(based_on, answer)


def nli_verdict(p, t_contra=0.5, t_entail=0.5):
    if p["contradiction"] >= t_contra:
        return "모순"
    if p["entailment"] >= t_entail:
        return "적합"
    return "애매"


def llm_judge(router, min_tier, answer, question):
    d, rec = router.call("fit_judge", min_tier, "guard:fit_judge",
                         validate=lambda x: None if x.get("verdict") in ("적합", "모순", "무관") else "verdict 값 오류",
                         answer=answer, question=question)
    return (d or {}).get("verdict"), (d or {}).get("reason", ""), rec


def check_followup(answer, question, based_on, premise, nli=None, router=None, min_tier=3, mode="veto",
                   t_contra=None, t_entail=None, quote="fuzzy"):      # 기준값은 설정 interview.nli (Q-24)
    from interview_app.s2.lab.cfg import T_CONTRA, T_ENTAIL
    t_contra = T_CONTRA if t_contra is None else t_contra
    t_entail = T_ENTAIL if t_entail is None else t_entail
    """반환: {"ok", "verdict", "by", "quote_ok", "nli", "llm", "sec"}. based_on=None이면 인용 확인을 건너뛴다."""
    t0 = time.perf_counter()
    rec = {"quote_ok": None, "nli": None, "llm": None}
    if based_on is not None and quote != "off":
        rec["quote_ok"] = quote_ok(based_on, answer, quote)
        if not rec["quote_ok"]:
            return {**rec, "ok": False, "verdict": "근거 인용 없음", "by": "code", "sec": time.perf_counter() - t0}
    if mode in ("nli", "cascade", "veto") and nli is not None:
        p = nli.probs(answer, [premise or question])[0]
        rec["nli"] = {k: round(v, 4) for k, v in p.items()}
        v = nli_verdict(p, t_contra, t_entail)
        if mode == "nli" or v == "적합" or (mode == "veto" and v == "모순"):
            return {**rec, "ok": v == "적합", "verdict": v, "by": "nli", "sec": time.perf_counter() - t0}
    if router is None:
        return {**rec, "ok": False, "verdict": "애매", "by": "nli", "sec": time.perf_counter() - t0}
    v, why, _ = llm_judge(router, min_tier, answer, question)
    rec["llm"] = {"verdict": v, "reason": why}
    return {**rec, "ok": v == "적합", "verdict": v or "판정 실패", "by": "llm", "sec": time.perf_counter() - t0}


def nli_margin(c):
    p = (c.get("check") or {}).get("nli")
    return (p["entailment"] - p["contradiction"]) if p else -1.0


# ---------------------------------------------------------------- LangGraph 서브그래프
class GS(TypedDict, total=False):
    answer: str                 # 꼬리 질문의 근거가 된 직전 답변 원문
    evidence: str               # RAG로 찾은 근거 문서 (수정할 때 참고)
    tier: int                   # 프롬프트에 들어간 내용의 최소 tier (라우팅)
    cands: list                 # [{question, based_on, premise, check}]
    attempt: int
    result: dict


def build_guard_graph(nli, router, mode="veto", t_contra=None, t_entail=None, quote="fuzzy", max_revise=1):
    from langgraph.graph import StateGraph, START, END

    def check(s: GS):
        cands = [dict(c) for c in s["cands"]]
        c = cands[-1]
        c["check"] = check_followup(s["answer"], c["question"], c.get("based_on", ""), c.get("premise", ""), nli, router,
                                    s.get("tier", 3), mode, t_contra, t_entail, quote)
        return {"cands": cands}

    def route(s: GS):
        if s["cands"][-1]["check"]["ok"]:
            return "done"
        return "revise" if s.get("attempt", 0) < max_revise else "pick"

    def revise(s: GS):
        last = s["cands"][-1]
        why = last["check"]["verdict"]
        d, _ = router.call("followup_fix", s.get("tier", 3), "guard:revise",
                           validate=lambda x: None if isinstance(x.get("question"), str) and len(x["question"]) >= 5 else "question 없음",
                           issue=why, answer=s["answer"], question=last["question"], evidence=s.get("evidence") or "(없음)")
        new = {"question": (d or {}).get("question") or last["question"], "based_on": (d or {}).get("based_on", ""),
               "premise": (d or {}).get("premise", ""), "revised": True}
        return {"cands": s["cands"] + [new], "attempt": s.get("attempt", 0) + 1}

    def done(s: GS):
        c = s["cands"][-1]
        return {"result": {"question": c["question"], "ok": True, "comment": "", "chosen": len(s["cands"]) - 1}}

    def pick(s: GS):
        best = max(range(len(s["cands"])), key=lambda i: nli_margin(s["cands"][i]))
        c = s["cands"][best]
        return {"result": {"question": c["question"], "ok": False, "chosen": best,
                           "comment": f"꼬리 질문 검사 2회 실패({', '.join(x['check']['verdict'] for x in s['cands'])}). "
                                      f"NLI 수치가 더 높은 후보를 냈으나 신뢰도 낮음"}}

    g = StateGraph(GS)
    for n, f in [("check", check), ("revise", revise), ("done", done), ("pick", pick)]:
        g.add_node(n, f)
    g.add_edge(START, "check")
    g.add_conditional_edges("check", route, ["done", "revise", "pick"])
    g.add_edge("revise", "check")
    g.add_edge("done", END)
    g.add_edge("pick", END)
    return g.compile()
