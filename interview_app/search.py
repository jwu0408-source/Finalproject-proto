"""공용 검색 `search(질의, 필터)` 하나 (CLAUDE.md §1, RAG-09). 회사 문서(doc_chunks)를 필터 → BM25 ∥ bge-m3 → RRF(k=60) → Top K.

- 이력서 쪽 검색(S0)은 DB 검색 짝(retrieval_pairs) 실행기(s0/lab/retrieve.py)가 같은 BM25·RRF 부품(s0/lab/text.py)을 쓴다.
  여기는 회사 문서 대상이고, 이력서를 대상으로 하려면 application_id가 있어야 한다(없으면 오류로 멈춤).
- tier 0 문서(기준 문서)는 지정한 호출에서만(allow_tier0=True) 대상이 된다. tier 1·2는 외부 경로에서 쓸 수 없으므로 on-prem 호출만(onprem=True).
- 벡터가 없거나 모델이 다르면 섞어 비교하지 않고 대체 순위(문자 n-gram)로 가며 flags에 남긴다(dense_standin).
- 순위는 RRF. 유사도·RRF 값은 참고값이고 판정 문턱으로 쓰지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import psycopg

from interview_app.s0.lab.cfg import POOL, RRF_K
from interview_app.s0.lab.text import bm25_rank, rrf, standin_dense_rank


class SearchError(ValueError):
    """검색 호출이 규칙에 맞지 않음 → 조용히 넘어가지 않고 멈춘다."""


@dataclass
class SearchSpec:
    bm25_text: str
    dense_text: str | None = None            # 없으면 bm25_text
    doc_types: list[str] | None = None
    tiers: list[int] = field(default_factory=lambda: [3])
    doc_id_like: list[str] | None = None     # 'UNT-A%' · 'CRT-JDC-BE%' 같은 패턴
    dept: str | None = None                  # dept 배열에 이 직군이 있어야 함
    level: str | None = None
    exclude_secs: list[str] | None = None
    unit_dept: str | None = None             # 단위 코드(unit_code)만 이 직군 또는 COMMON 주제·직군 미지정 문서로 좁힌다 (JD 등 다른 종류는 그대로)
    top_k: int = 3
    allow_tier0: bool = False                # 키 조회·지정 검색이 아닌 호출이 tier 0을 쓰려면 명시
    onprem: bool = False                     # tier 1·2는 온프레미스 경로에서만
    application_id: int | None = None        # 이력서를 대상으로 할 때만(지금 이 함수는 회사 문서만이라 쓰지 않음)
    target: str = "company_docs"


@dataclass
class Hit:
    chunk_id: str
    doc_id: str
    heading: str
    rrf: float
    nrrf: float                              # 두 검색기 모두 1위일 때 1.0 (기록용)
    dense_rank: int | None
    bm25_rank: int | None
    algo: str | None = None
    tier: int | None = None
    sec: str | None = None
    related: list[str] = field(default_factory=list)
    doc_type: str | None = None


@dataclass
class SearchResult:
    hits: list[Hit]
    candidates: int
    flags: list[str]


def _check(spec: SearchSpec) -> None:
    if spec.target == "resume" and spec.application_id is None:
        raise SearchError("이력서 검색에는 application_id 필터가 필수입니다")
    tiers = set(spec.tiers)
    if not tiers <= {0, 1, 2, 3}:
        raise SearchError(f"tier 값이 0~3 밖입니다: {sorted(tiers)}")
    if 0 in tiers and not spec.allow_tier0:
        raise SearchError("tier 0 문서는 지정 검색(allow_tier0)에서만 씁니다")
    if tiers & {1, 2} and not spec.onprem:
        raise SearchError("tier 1·2 문서는 온프레미스 경로에서만 검색합니다(RAG-17)")


def search(conn: psycopg.Connection, spec: SearchSpec, embedder: Callable | None = None) -> SearchResult:
    _check(spec)
    flags: list[str] = []
    sql = ["""SELECT chunk_id, doc_id, heading, chunk_text, embed_text, embedding IS NOT NULL, embed_model, algo, tier, sec,
                     related, doc_type
              FROM v_search_chunks WHERE tier = ANY(%(tiers)s)"""]
    args: dict = {"tiers": list(spec.tiers)}
    if spec.doc_types:
        sql.append("AND doc_type = ANY(%(types)s)")
        args["types"] = spec.doc_types
    if spec.doc_id_like:
        sql.append("AND doc_id LIKE ANY(%(like)s)")
        args["like"] = spec.doc_id_like
    if spec.dept:
        sql.append("AND %(dept)s = ANY(dept)")
        args["dept"] = spec.dept
    if spec.level:
        sql.append("AND %(level)s = ANY(level)")
        args["level"] = spec.level
    if spec.unit_dept:
        sql.append("AND (doc_type <> 'unit_code' OR %(udept)s = ANY(dept) OR topic = 'COMMON' OR cardinality(dept) = 0)")
        args["udept"] = spec.unit_dept
    if spec.exclude_secs:
        sql.append("AND NOT (sec = ANY(%(xsec)s))")
        args["xsec"] = spec.exclude_secs
    with conn.cursor() as cur:
        cur.execute(" ".join(sql) + " ORDER BY chunk_id", args)
        cols = ["chunk_id", "doc_id", "heading", "text", "embed_text", "has_vec", "model", "algo", "tier", "sec", "related", "doc_type"]
        cands = [dict(zip(cols, r)) for r in cur.fetchall()]
    if not cands:
        return SearchResult([], 0, ["no_candidates"])

    bm = [cands[i]["chunk_id"] for i, _ in bm25_rank(spec.bm25_text, [c["heading"] + "\n" + c["text"] for c in cands])[:POOL]]
    if not bm:
        flags.append("bm25_empty")
    dense_q = spec.dense_text or spec.bm25_text
    vec: list[str] = []
    models = {c["model"] for c in cands}
    if embedder is not None and all(c["has_vec"] for c in cands) and models == {embedder.name}:
        qv = embedder([dense_q])[0]
        lit = "[" + ",".join(f"{x:.7f}" for x in qv) + "]"
        with conn.cursor() as cur:
            cur.execute("""SELECT chunk_id FROM v_search_chunks WHERE chunk_id = ANY(%s)
                           ORDER BY embedding <=> %s::vector LIMIT %s""", ([c["chunk_id"] for c in cands], lit, POOL))
            vec = [r[0] for r in cur.fetchall()]
    else:
        if embedder is not None and (any(c["has_vec"] for c in cands) or models - {None}):
            flags.append("embed_model_mismatch_or_partial")      # 섞어 비교하지 않는다
        flags.append("dense_standin")
        vec = [cands[i]["chunk_id"] for i, _ in standin_dense_rank(dense_q, [c["embed_text"] for c in cands])[:POOL]]

    fused = rrf([l for l in (bm, vec) if l])
    best = 2 / (RRF_K + 1)
    by = {c["chunk_id"]: c for c in cands}
    b_rank = {c: r for r, c in enumerate(bm, 1)}
    d_rank = {c: r for r, c in enumerate(vec, 1)}
    hits = [Hit(cid, by[cid]["doc_id"], by[cid]["heading"], round(score, 5), round(score / best, 3),
                d_rank.get(cid), b_rank.get(cid), by[cid]["algo"], by[cid]["tier"], by[cid]["sec"],
                by[cid]["related"] or [], by[cid]["doc_type"])
            for cid, score in fused[:spec.top_k]]
    return SearchResult(hits, len(cands), flags)
