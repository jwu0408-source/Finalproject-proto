"""검색용 텍스트 처리: 한국어 BM25(Kiwi 형태소), 대체 임베딩, RRF."""
from __future__ import annotations

import math
from collections import Counter
from functools import lru_cache

from interview_app.s0.lab.cfg import POOL, RRF_K     # 설정 한 곳 (search.rrf_k · candidates_per_retriever)

_KEEP = ("NNG", "NNP", "SL", "SH", "SN", "XR", "VV", "VA")


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi
    return Kiwi()


def tokens(text: str) -> list[str]:
    """명사·외국어·어근·용언 어간만. 조사·어미를 버려 'Kafka를'과 'Kafka'가 같은 낱말이 된다 (TRD 8.4)."""
    out = []
    for t in _kiwi().tokenize(text):
        if not t.tag.startswith(_KEEP):
            continue
        form = t.form.lower() if t.tag == "SL" else t.form
        if t.tag in ("VV", "VA") and len(form) < 2:
            continue                       # '하', '되' 같은 한 글자 용언은 잡음
        out.append(form)
    return out


def bm25_rank(query: str, docs: list[str], k1: float = 1.5, b: float = 0.75) -> list[tuple[int, float]]:
    """(문서 번호, 점수) 내림차순. 점수 0인 문서는 뺀다. IDF는 후보 집합 안에서 계산한다."""
    toks = [tokens(d) for d in docs]
    n = len(toks)
    if n == 0:
        return []
    avg = sum(len(t) for t in toks) / n or 1.0
    df = Counter(w for t in toks for w in set(t))
    q = set(tokens(query))
    scored = []
    for i, t in enumerate(toks):
        tf = Counter(t)
        s = 0.0
        for w in q:
            if tf[w] == 0:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(t) / avg))
        if s > 0:
            scored.append((i, s))
    return sorted(scored, key=lambda x: -x[1])


def standin_dense_rank(query: str, docs: list[str]) -> list[tuple[int, float]]:
    """bge-m3를 쓸 수 없을 때의 대체 순위 (문자 2~3그램 TF-IDF 코사인).
    의미 검색이 아니라 표면 유사도라 BM25와 겹친다. 결과에 'dense_standin'을 남긴다."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_similarity
    if not docs:
        return []
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 3))
    m = vec.fit_transform(docs + [query])
    sims = cosine_similarity(m[-1], m[:-1]).ravel()
    return sorted(((i, float(s)) for i, s in enumerate(sims) if s > 0), key=lambda x: -x[1])


def rrf(rank_lists: list[list[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """순위만 써서 합친다 (점수 척도가 다른 BM25·코사인을 그대로 더하지 않기 위해)."""
    score: dict[str, float] = {}
    for lst in rank_lists:
        for r, key in enumerate(lst, 1):
            score[key] = score.get(key, 0.0) + 1.0 / (k + r)
    return sorted(score.items(), key=lambda x: -x[1])
