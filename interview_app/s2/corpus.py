"""S2 근거 문서 로드와 검색기. 실험실(exp/search.py·exp/corpus.py)이 쓰던 인메모리 모양을 DB(v_search_chunks)에서 만들어, 이식한 면접 노드가 그대로 쓴다.

- 청크 dict 칸: id(=chunk_id), doc, sec, title, heading, doc_type, tier, stages, disclosure, status, topic, dept, level, ct_band, related, forbid,
  text, embed_text, paired_doc, algo, format('B' = JD 섹션).
- 검색은 이 면접 코드가 쓰는 한 곳: 메타 필터(mask) → BM25 ∥ bge-m3 → RRF → Top k. 절대 점수 관문은 없다(FR-79·80, Q-27).
- 벡터는 DB embedding 칸을 한 번 읽어 행렬로 둔다. 하나라도 없거나 모델이 섞이면 대체 순위(문자 n-gram)로 가고 flags에 남긴다(dense_standin).
- 재정렬기(CE)는 답변이 질문과 관련 있는지 재는 데만 쓴다(질문, 답변). 순위는 RRF 그대로.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Callable

import numpy as np
import psycopg

from interview_app.s0.lab.cfg import RRF_K
from interview_app.s0.lab.text import standin_dense_rank

KEEP_TAGS = ("NNG", "NNP", "VV", "VA", "XR", "SL", "SH")


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi
    return Kiwi()


def toks(text: str) -> list[str]:
    return [t.form.lower() for t in _kiwi().tokenize(text) if t.tag.startswith(KEEP_TAGS)]


def load_chunks(conn: psycopg.Connection) -> tuple[list[dict], np.ndarray | None, str | None]:
    """활성 코퍼스 판의 청크 전부. 반환: (청크 목록, 임베딩 행렬 또는 None, 임베딩 모델 이름)."""
    cur = conn.execute("""SELECT c.chunk_id, c.doc_id, c.sec, d.title, c.heading, c.doc_type, c.tier, c.stages, c.disclosure, c.status,
                                 c.topic, c.dept, c.level, c.ct_band, c.related, c.forbid, c.chunk_text, c.embed_text, c.paired_doc,
                                 c.algo, c.embedding::text, c.embed_model
                          FROM v_search_chunks c JOIN company_docs d USING (doc_id) ORDER BY c.chunk_id""")
    chunks, vecs, models = [], [], set()
    for (cid, doc, sec, title, head, dtype, tier, stages, disc, status, topic, dept, level, band, related, forbid, text, embed_text,
         paired, algo, emb, model) in cur.fetchall():
        chunks.append({"id": cid, "doc": doc, "sec": sec, "title": title, "heading": head, "doc_type": dtype, "tier": tier,
                       "stages": list(stages or []), "disclosure": disc, "status": status, "topic": topic, "dept": list(dept or []),
                       "level": list(level or []), "ct_band": list(band) if isinstance(band, (list, tuple)) else ([band] if band else []),
                       "related": list(related or []), "forbid": list(forbid or []), "text": text, "embed_text": embed_text,
                       "paired_doc": paired, "algo": algo, "format": "B" if doc.startswith("CRT-JDC-") else ""})
        vecs.append(emb)
        if model:
            models.add(model)
    ok = bool(chunks) and all(vecs) and len(models) == 1
    mat = np.array([[float(x) for x in v.strip("[]").split(",")] for v in vecs], dtype="float32") if ok else None
    return chunks, mat, (next(iter(models)) if ok else None)


class Searcher:
    """exp/search.Searcher와 같은 모양(mask·hybrid·pair_score·enc)."""

    def __init__(self, chunks: list[dict], matrix: np.ndarray | None, embedder: Callable | None = None, reranker=None):
        from rank_bm25 import BM25Okapi
        self.chunks, self.mat, self.embedder, self.reranker = chunks, matrix, embedder, reranker
        self.by_id = {c["id"]: i for i, c in enumerate(chunks)}
        self.bm25 = BM25Okapi([toks(c["embed_text"]) for c in chunks]) if chunks else None
        self.flags: set[str] = set()
        if matrix is None or embedder is None:
            self.flags.add("dense_standin")

    # --- 필터
    def mask(self, fn: Callable[[dict], bool]) -> np.ndarray:
        return np.array([bool(fn(c)) for c in self.chunks])

    # --- 순위
    def bm25_rank(self, query: str, mask: np.ndarray, n: int):
        s = np.asarray(self.bm25.get_scores(toks(query)), dtype=float)
        s[~mask] = -np.inf
        order = [int(i) for i in np.argsort(-s) if np.isfinite(s[i]) and s[i] > 0]
        return order[:n], s

    def dense_rank(self, query: str, mask: np.ndarray, n: int):
        if self.mat is not None and self.embedder is not None:
            q = np.asarray(self.embedder([query])[0], dtype="float32")
            sims = self.mat @ q
            sims = np.where(mask, sims, -np.inf)
            return [int(i) for i in np.argsort(-sims) if np.isfinite(sims[i])][:n]
        idx = np.where(mask)[0]
        rank = standin_dense_rank(query, [self.chunks[i]["embed_text"] for i in idx])
        return [int(idx[i]) for i, _ in rank][:n]

    def hybrid(self, q_bm25: str, mask: np.ndarray, q_dense: str | None = None, n: int = 20) -> dict:
        """반환: {'hybrid','bm25','dense'} 각 순위 목록(청크 인덱스), 'bm25_top' 점수."""
        bm, bm_s = self.bm25_rank(q_bm25, mask, n * 2)
        dn = self.dense_rank(q_dense or q_bm25, mask, n * 2)
        score: dict[int, float] = {}
        for lst in (bm, dn):
            for pos, i in enumerate(lst):
                score[i] = score.get(i, 0.0) + 1.0 / (RRF_K + pos + 1)
        fused = [i for i, _ in sorted(score.items(), key=lambda x: -x[1])]
        return {"hybrid": fused[:n], "bm25": bm[:n], "dense": dn[:n], "bm25_top": float(bm_s[bm[0]]) if bm else 0.0}

    # --- 관련도 (참고·분기용): CE(질문, 답변)
    def pair_score(self, a: str, b: str) -> float | None:
        if self.reranker is None:
            return None
        return float(self.reranker.score_many([(a, b)])[0])

    @property
    def enc(self):
        outer = self

        class _Enc:
            def encode(self, texts, cache=False):
                if outer.embedder is None:
                    raise RuntimeError("임베더 없음")
                return np.asarray(outer.embedder(texts), dtype="float32")
        return _Enc()
