"""S2 공통 글 도구 (rag_lab/exp/corpus.py·lab/llm.py·exp/llm.py에서 복사). 프롬프트 채우기, JSON 꺼내기, 인용 확인, 점수 키 맞추기."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

PROMPTS = Path(__file__).resolve().parent / "prompts"
COMPANY_OLD, COMPANY = "모아테크", "정돌테크"        # 프롬프트 초안의 가상 회사 이름 (코퍼스는 정돌테크, 11-09 L)


def render(name: str, **kw) -> str:
    text = (PROMPTS / f"{name}.md").read_text(encoding="utf-8").replace(COMPANY_OLD, COMPANY)
    for k, v in kw.items():
        text = text.replace("{{" + k + "}}", str(v))
    left = re.findall(r"\{\{(\w+)\}\}", text)
    if left:
        raise KeyError(f"프롬프트 {name}에 채우지 않은 자리: {left}")
    return text


def prompt_version(name: str) -> str:
    return hashlib.sha1((PROMPTS / f"{name}.md").read_bytes()).hexdigest()[:8]


def parse_json(text: str):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def norm_ws(s) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def quote_in(quote, source) -> bool:
    """인용문이 원문에 그대로 있는지 (공백 차이와 앞뒤 따옴표만 허용)."""
    q = norm_ws(quote).strip("\"'“”‘’ .")
    return len(q) >= 5 and q in norm_ws(source)


def _num(v):
    if isinstance(v, dict):                         # {"score": 20, ...} 형태
        v = v.get("score", v.get("점수"))
    try:
        return float(str(v).split("/")[0])            # "20/30" 형태도 허용
    except (TypeError, ValueError):
        return None


def match_scores(r, items):
    """LLM이 키 이름을 다르게 써도 받는다: key, 항목 이름(한국어), 이름 일부, 목록 형태."""
    raw = r.get("scores", r.get("점수", r)) if isinstance(r, dict) else {}
    if isinstance(raw, list):                       # [{"key": "fit", "score": 30}, ...]
        raw = {str(x.get("key") or x.get("name") or x.get("항목")): x for x in raw if isinstance(x, dict)}
    if not isinstance(raw, dict):
        return {}
    norm = lambda t: re.sub(r"[\s()（）·\-_/]", "", str(t)).lower()
    got = {}
    for x in items:
        cands = [x["key"], x["name"], x["name"].split("(")[0], x["name"].split("·")[0]]
        for k, v in raw.items():
            nk = norm(k)
            if any(nk == norm(c) or (len(norm(c)) >= 2 and norm(c) in nk) for c in cands):
                n = _num(v)
                if n is not None:
                    got[x["key"]] = n
                    break
    return got
