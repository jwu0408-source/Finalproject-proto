"""S1.retrieve의 DB 쪽 (코딩 TRD 5장): 직무 필터 → bge-m3 ∥ BM25 → RRF Top 3 (공용 search() 호출) + 출제 입력 B안(CT-19).

- 검색 대상 = 단위 코드 UNT-A(설명서만 임베딩) + 지원 직무의 JD 체크리스트 CRT-JDC-<직무> (둘 다 tier 0, 지정 검색이라 allow_tier0).
- 질의(D2T): 벡터 = HyDE 가상 설명서 + 요약 알고리즘·약점 태그 + 틀린 문제의 필요 알고리즘, BM25 = 약점 태그 + 사용 알고리즘 + 실패 패턴 + 필요 알고리즘.
- 출제 입력 B안: Top 3 단위 코드의 related를 따라 **tier 3 문서만**(상세판 tier 2는 paired_doc 공개판으로 바꾸고, 없으면 뺀다), 문서마다 상위 2섹션, 전체 최대 6섹션.
  tier 1·2·forbid 문서가 프롬프트에 들어가지 않는다(RAG-17). HyDE·코드 원문은 출제 프롬프트에 넣지 않는다(CT-16).
"""
from __future__ import annotations

import re

import psycopg

from interview_app.config import Settings
from interview_app.s1.engine import problems as PR
from interview_app.search import Hit, SearchSpec, search

UNIT_LIKE = "UNT-A%"                      # 08 기본 단위 코드(방해 문서)는 UNT-A 접두어로 제외
JD_LIKE = "CRT-JDC-{job}%"
CODE_BLOCK = re.compile(r"```[a-zA-Z]*\n(.*?)```", re.S)


def bm25_query(summary: dict, need: list[str] | None = None) -> str:
    return " ".join((summary.get("weakness_tags") or []) + (summary.get("algorithms") or []) +
                    [summary.get("failed_groups") or ""] + (need or []))


def need_terms(res12: dict) -> list[str]:
    """틀린 문제(부분 점수 100 미만)에 원래 필요했던 알고리즘 유형 이름. 서버가 아는 출제 정보라 LLM 호출이 없다(후속 실험 2)."""
    out = []
    for no in ("1", "2"):
        r = res12.get(no) or {}
        if r.get("pid") and (r.get("partial", 100) < 100):
            t = PR.TYPE_NAMES.get(PR.get(r["pid"])["type"])
            if t and t not in out:
                out.append(t)
    return out


def unit_types(conn: psycopg.Connection) -> set[str]:
    """코퍼스에 단위 코드가 있는 알고리즘 유형(critic '보강 필요 유형' 판정용)."""
    rows = conn.execute("SELECT DISTINCT algo FROM v_search_chunks WHERE doc_type='unit_code' AND algo IS NOT NULL").fetchall()
    return {r[0] for r in rows}


def jd_types(conn: psycopg.Connection, chunk_ids: list[str]) -> dict[str, list[str]]:
    if not chunk_ids:
        return {}
    cur = conn.execute("SELECT chunk_id, algo_keys FROM v_jdc_algo WHERE chunk_id = ANY(%s)", (chunk_ids,))
    return {cid: list(keys or []) for cid, keys in cur.fetchall()}


def _row(h: Hit, types: list[str]) -> dict:
    return {"id": h.sec, "doc": h.doc_id, "kind": "unit" if h.doc_type == "unit_code" else "jd", "title": h.heading, "types": types,
            "tier": h.tier, "rrf": h.rrf, "nrrf": h.nrrf, "dense_rank": h.dense_rank, "bm25_rank": h.bm25_rank, "chunk_id": h.chunk_id}


def retrieve(conn: psycopg.Connection, settings: Settings, embedder, job: str | None, hyde: str, summary: dict,
             need: list[str] | None = None) -> dict:
    """lab search.retrieve와 같은 결과 모양: {top, nrrf, flags, query, candidates}."""
    like = [UNIT_LIKE, JD_LIKE.format(job=job) if job else "CRT-JDC-%"]
    dense_q = (hyde or "") + "\n" + " ".join(summary.get("algorithms") or []) + " " + " ".join(summary.get("weakness_tags") or []) \
        + (" " + " ".join(need) if need else "")
    bm_q = bm25_query(summary, need)
    top_k = settings.get("coding.top_k")
    flags: list[str] = []
    unit_dept = job
    if job:                                              # 단위 코드가 3개 미만이면 직군 필터를 푼다(lab 동작)
        n = conn.execute("""SELECT count(*) FROM v_search_chunks WHERE doc_id LIKE 'UNT-A%%' AND tier=0
                            AND (%s = ANY(dept) OR topic='COMMON' OR cardinality(dept)=0)""", (job,)).fetchone()[0]
        if n < settings.get("coding.unit_filter_min"):
            unit_dept = None
            flags.append("job_filter_relaxed_units")
    spec = SearchSpec(bm25_text=bm_q, dense_text=dense_q, doc_types=["unit_code", "criteria"], tiers=[0], doc_id_like=like,
                      unit_dept=unit_dept, top_k=max(top_k, 10), allow_tier0=True)
    res = search(conn, spec, embedder)
    flags += res.flags
    if not res.hits:
        return {"top": [], "nrrf": 0.0, "flags": flags + ["no_corpus"], "query": {"dense": dense_q[:1500], "bm25": bm_q, "need": need or []},
                "candidates": []}
    jd = jd_types(conn, [h.chunk_id for h in res.hits if h.doc_type != "unit_code"])
    rows = [_row(h, [h.algo] if h.doc_type == "unit_code" and h.algo else jd.get(h.chunk_id, [])) for h in res.hits]
    top = rows[:top_k]
    return {"top": top, "nrrf": top[0]["nrrf"], "flags": flags,
            "query": {"dense": dense_q[:1500], "bm25": bm_q, "need": need or []}, "candidates": rows[:10],
            "_related": {h.sec: h.related for h in res.hits[:top_k] if h.doc_type == "unit_code"}}


def unit_payload(conn: psycopg.Connection, sec: str) -> dict | None:
    """출제 프롬프트용 단위 코드: 설명서 본문(chunk_text) + 코드 원문(문서 원문의 코드 블록). tier 0 기준 문서라 외부 경로 허용."""
    row = conn.execute("""SELECT c.sec, c.heading, c.chunk_text, d.raw_text FROM doc_chunks c JOIN company_docs d USING (doc_id)
                          WHERE c.sec=%s AND d.tier=0""", (sec,)).fetchone()
    if not row:
        return None
    m = CODE_BLOCK.search(row[3] or "")
    return {"id": row[0], "title": row[1], "text": row[2], "code": m.group(1).rstrip() if m else ""}


def related_docs(conn: psycopg.Connection, settings: Settings, embedder, related_by_unit: dict[str, list[str]], query: str,
                 job: str | None) -> tuple[list[dict], list[str], list[str]]:
    """출제 입력 B안. 반환: (프롬프트에 넣을 섹션들, 넣은 문서 ID, 기록할 flags).
    tier 3이 아니거나 상세판인데 공개판이 없으면 뺀다. 같은 질의·직군으로 문서마다 상위 N섹션, 전체 최대 M섹션."""
    per_doc, max_total = settings.get("coding.related_sections_per_doc"), settings.get("coding.related_sections_max")
    flags: list[str] = []
    wanted: list[str] = []
    for ids in related_by_unit.values():
        for did in ids:
            if did not in wanted:
                wanted.append(did)
    docs: list[str] = []
    for did in wanted:
        row = conn.execute("SELECT tier, paired_doc FROM v_search_chunks WHERE doc_id=%s LIMIT 1", (did,)).fetchone()
        if row is None:
            flags.append(f"related_missing:{did}")
            continue
        tier, paired = row
        if tier != 3 and paired:                       # 상세판(tier 2) → 공개판
            t2 = conn.execute("SELECT tier FROM v_search_chunks WHERE doc_id=%s LIMIT 1", (paired,)).fetchone()
            did, tier = (paired, t2[0]) if t2 else (did, tier)
        if tier != 3:
            flags.append(f"related_not_tier3:{did}")
            continue
        if did not in docs:
            docs.append(did)
    sections, used_docs = [], []
    for did in docs:
        if len(sections) >= max_total:
            break
        res = search(conn, SearchSpec(bm25_text=query, doc_id_like=[did], tiers=[3], dept=job, top_k=per_doc), embedder)
        if not res.hits and job:                       # 직군 필터로 비면 직군 없이 한 번 더
            res = search(conn, SearchSpec(bm25_text=query, doc_id_like=[did], tiers=[3], top_k=per_doc), embedder)
        for h in res.hits:
            if len(sections) >= max_total:
                break
            text = conn.execute("SELECT chunk_text FROM v_search_chunks WHERE chunk_id=%s", (h.chunk_id,)).fetchone()[0]
            sections.append({"id": h.sec or h.chunk_id, "title": h.heading, "text": text, "code": ""})
            if did not in used_docs:
                used_docs.append(did)
    return sections, used_docs, flags
