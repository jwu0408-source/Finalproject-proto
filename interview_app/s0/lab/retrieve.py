"""검색 실행기: retrieval_pairs → resume_evidence + resume_similarity (DB 0005, 이력서 TRD v0.3 7절 3~5번 노드).

짝 하나마다
  hybrid     : 필터(문서 종류·tier·단계·직무·레벨) → 이력서 항목마다 BM25 ∥ 벡터 → 모든 순위를 RRF → 상위 top_k
  designated : 지정 문서 섹션을 그대로 가져온다 (유사도 검색 아님)
  hyde       : 합격 후 단계라 1차에서는 실행하지 않는다
  tech_vs_hrq_req (B8, 11-08 D27): 요건 → 이력서. 공고의 HRQ 요건 항목(v_posting_requirements)마다 그 지원자의
               이력서 항목을 BM25 ∥ 벡터 → RRF로 찾아 resume_similarity에 남긴다 (application_id 안에서만)
11-08 (DB 0014·0015): 비활성(inactive) 짝은 돌리지 않는다. '<hrq>' = 공고 hrq_doc.
  exclude_secs와 '[대체됨'으로 시작하는 청크(옛 HRQ s2)는 검색 대상에서 뺀다 (DB ㉡ + 이력서 안전장치 ㉠).
resume_evidence   : 짝별 최종 근거 (항목을 합친 순위, 참고 점수는 항목 중 최고)
resume_similarity : 같은 근거를 항목별로 (항목마다 BM25·벡터 순위, 참고 점수) — 계정주 11-06 18시
근거가 없으면 chunk_id·rank가 NULL인 행 하나를 남긴다 ("근거 없음"은 역량 부족이 아니다).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from interview_app.s0.lab.text import POOL, bm25_rank, rrf, standin_dense_rank


@dataclass
class AppCtx:
    application_id: int
    code: str
    posting_code: str
    job_family: str
    hrq_doc: str | None
    level: str          # 경력 구간 = DB SQL career_band (못 정하면 공고 레벨로 검색만). 이력서의 '신입/경력' 자기 표기는 쓰지 않음 (A3)
    notes: list[str] = field(default_factory=list)


def app_context(cur, app_id: int) -> AppCtx:
    cur.execute("""SELECT a.application_id, c.candidate_code, p.posting_code, p.job_family, p.hrq_doc,
                          p.career_level, h.career_band
                   FROM applications a JOIN candidates c USING (candidate_id)
                   JOIN job_postings p USING (posting_code)
                   JOIN v_hard_filter h USING (application_id)
                   WHERE a.application_id = %s""", (app_id,))
    aid, code, posting, fam, hrq, posting_level, band = cur.fetchone()
    ctx = AppCtx(aid, code, posting, fam, hrq, band or posting_level)
    if band is None:      # 미판정 경력이 있어 SQL이 구간을 못 정함 → 공고 레벨로 검색하고 표시
        ctx.notes.append("level_from_posting")
    return ctx


def query_units(cur, app_id: int, fields: list[str]) -> list[dict]:
    cur.execute("""SELECT unit_id, source_field, source_ord, original, summary, embedding IS NOT NULL, embed_model
                   FROM resume_text_units
                   WHERE application_id = %s AND phase = 'screening' AND source_field = ANY(%s)
                   ORDER BY source_field, source_ord""", (app_id, fields))
    cols = ["unit_id", "field", "ord", "original", "summary", "has_vec", "embed_model"]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def candidates(cur, pair: dict, ctx: AppCtx) -> list[dict]:
    sql = """SELECT chunk_id, doc_id, heading, chunk_text, embed_text, embedding IS NOT NULL, embed_model
             FROM v_search_chunks
             WHERE doc_type = ANY(%(types)s) AND tier = ANY(%(tiers)s) AND %(stage)s = ANY(stages)"""
    args = {"types": pair["target_doc_types"], "tiers": pair["target_tiers"], "stage": pair["target_stage"]}
    if pair.get("target_doc_ids"):
        sql += " AND doc_id LIKE ANY(%(docs)s)"
        args["docs"] = doc_patterns(pair, ctx)
    if pair.get("target_secs"):
        sql += " AND sec = ANY(%(secs)s)"
        args["secs"] = pair["target_secs"]
    if pair.get("exclude_secs"):                    # 0015 ㉡: 옛 HRQ s2
        sql += " AND NOT (sec = ANY(%(xsecs)s))"
        args["xsecs"] = pair["exclude_secs"]
    if "<hrq>" in "".join(pair.get("target_doc_ids") or []):
        # ㉠ 안전장치 (11-08 12:19): HRQ 짝에서 '[대체됨'으로 시작하는 섹션(옛 s2 문단)은 근거로 쓰지 않는다.
        # HRQ 짝에만 건다: GDE-01 s4처럼 옛 문장 + 새 문장이 한 섹션에 같이 있는 문서도 있어서.
        sql += " AND left(ltrim(chunk_text), 4) <> '[대체됨'"
    if "dept" in pair["filter_by"]:
        sql += " AND %(dept)s = ANY(dept)"
        args["dept"] = ctx.job_family
    if "level" in pair["filter_by"]:
        sql += " AND %(level)s = ANY(level)"
        args["level"] = ctx.level
    cur.execute(sql + " ORDER BY chunk_id", args)
    cols = ["chunk_id", "doc_id", "heading", "chunk_text", "embed_text", "has_vec", "embed_model"]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def dense_ranks(cur, unit: dict, cands: list[dict], notes: set[str]) -> tuple[list[str], str]:
    """벡터가 양쪽에 모두 있고 모델이 같으면 pgvector, 아니면 대체 순위. (순위, 방식)"""
    models = {c["embed_model"] for c in cands}
    if unit["has_vec"] and all(c["has_vec"] for c in cands) and models == {unit["embed_model"]}:
        cur.execute("""SELECT c.chunk_id FROM v_search_chunks c, resume_text_units u
                       WHERE u.unit_id = %s AND c.chunk_id = ANY(%s)
                       ORDER BY c.embedding <=> u.embedding LIMIT %s""",
                    (unit["unit_id"], [c["chunk_id"] for c in cands], POOL))
        return [r[0] for r in cur.fetchall()], "pgvector"
    if unit["has_vec"] or any(c["has_vec"] for c in cands):
        notes.add("embed_model_mismatch_or_partial")      # 섞어 비교하지 않는다 (TRD 12절)
    notes.add("dense_standin")
    q = unit["summary"] or unit["original"]
    return [cands[i]["chunk_id"] for i, _ in standin_dense_rank(q, [c["embed_text"] for c in cands])[:POOL]], "standin"


def run_hybrid(cur, pair: dict, ctx: AppCtx, reranker, reorder: bool = False) -> tuple[list[dict], list[int], set[str], list[dict]]:
    """reorder=False (11-07 15:16 계정주, 1차 기본): 순위는 RRF 그대로 두고 최종 상위 top_k에만 재정렬 점수(참고)를 붙인다.
    reorder=True: 후보 전체를 재정렬 점수로 다시 줄 세운다 (compare_rerank 비교용).
    근거: 1106d 비교 17건에서 Hit@1·Hit@3 같음, MRR +0.009, 검색 시간 약 23배."""
    notes: set[str] = set(ctx.notes)
    units = query_units(cur, ctx.application_id, pair["source_fields"])
    unit_ids = [u["unit_id"] for u in units]
    if not units:
        return [], unit_ids, notes | {"no_query_unit"}, []      # 100자 미만은 RDB에만 (11-06 결정 2)
    cands = candidates(cur, pair, ctx)
    if not cands:
        return [], unit_ids, notes | {"no_candidates"}, []
    by_id = {c["chunk_id"]: c for c in cands}
    lists = []
    per_unit: dict[int, dict] = {}                              # 항목별 순위·점수
    for u in units:
        if not u["summary"]:
            notes.add("no_summary_used_original")
        q = u["summary"] or u["original"]
        bm = [cands[i]["chunk_id"] for i, _ in bm25_rank(q, [c["heading"] + "\n" + c["chunk_text"] for c in cands])[:POOL]]
        if not bm:
            notes.add("bm25_empty")
        vec, mode = dense_ranks(cur, u, cands, notes)
        per_unit[u["unit_id"]] = {"unit": u, "mode": mode, "bm": {c: r for r, c in enumerate(bm, 1)},
                                  "vec": {c: r for r, c in enumerate(vec, 1)}, "rr": {}}
        lists += [bm, vec]
    pool = rrf([l for l in lists if l])[:POOL]
    scores: dict[str, float] = {}
    if reranker is not None:
        try:
            scored = pool if reorder else pool[: pair["top_k"]]   # 점수만 붙일 때는 보여 줄 근거만 계산
            pairs = [(u["summary"] or u["original"], by_id[cid]["chunk_text"]) for cid, _ in scored for u in units]
            flat = iter(reranker.score_many(pairs))               # 묶음 처리
            for cid, _ in scored:
                for u in units:
                    per_unit[u["unit_id"]]["rr"][cid] = next(flat)
                scores[cid] = max(per_unit[u["unit_id"]]["rr"][cid] for u in units)   # 항목 중 가장 강한 연결
            if reorder:
                pool = sorted(pool, key=lambda x: -scores[x[0]])
            else:
                notes.add("rerank_score_only")
        except Exception as e:                                # NaN·메모리 등: RRF 순서로 진행 (TRD 12절)
            notes.add(f"rerank_skipped:{type(e).__name__}")
            scores = {}
            for pu in per_unit.values():
                pu["rr"] = {}
    else:
        notes.add("rerank_skipped")
    rows, sims = [], []
    for rank, (cid, s) in enumerate(pool[: pair["top_k"]], 1):
        rows.append({"chunk_id": cid, "rank": rank, "rrf_score": s,
                     "bm25_rank": min((pu["bm"].get(cid, 99) for pu in per_unit.values()), default=99),
                     "vec_rank": min((pu["vec"].get(cid, 99) for pu in per_unit.values()), default=99),
                     "rerank_score": scores.get(cid)})
        for r in rows[-1:]:
            r["bm25_rank"] = None if r["bm25_rank"] == 99 else r["bm25_rank"]
            r["vec_rank"] = None if r["vec_rank"] == 99 else r["vec_rank"]
        for uid, pu in per_unit.items():
            sims.append({"unit_id": uid, "field": pu["unit"]["field"], "ord": pu["unit"]["ord"], "chunk_id": cid,
                         "bm25_rank": pu["bm"].get(cid), "vec_rank": pu["vec"].get(cid), "dense_mode": pu["mode"],
                         "rerank_score": pu["rr"].get(cid),
                         "rrf_score": unit_rrf(pu["bm"].get(cid), pu["vec"].get(cid))})   # 0014: 항목별 하이브리드 값 (상세 보기)
    return rows, unit_ids, notes, sims


def unit_rrf(bm: int | None, vec: int | None) -> float | None:
    """이력서 항목 하나의 하이브리드 값 = 1/(k+BM25 순위) + 1/(k+벡터 순위). 순위 기반이라 같은 질의 안에서만 비교한다."""
    from interview_app.s0.lab.text import RRF_K
    v = sum(1.0 / (RRF_K + r) for r in (bm, vec) if r)
    return v or None


def doc_patterns(pair: dict, ctx: AppCtx) -> list[str]:
    """'TAL-%' · 'CRT-JDC-<dept>' · '<hrq>' 같은 패턴. <dept> = 공고 직군(BE·AI·FE·EMB·DATA), <hrq> = 공고 hrq_doc (0014).
    hrq_doc이 없는 공고에서 '<hrq>'는 아무것도 잡지 않는다 (빈 문자열 LIKE)."""
    return [d.replace("<dept>", ctx.job_family).replace("<hrq>", ctx.hrq_doc or "\x00") for d in pair["target_doc_ids"]]


def run_designated(cur, pair: dict, ctx: AppCtx) -> tuple[list[dict], list[int], set[str], list[dict]]:
    """지정 문서 섹션을 순서대로, 최대 top_k (유사도 없음)."""
    units = query_units(cur, ctx.application_id, pair["source_fields"])
    unit_ids = [u["unit_id"] for u in units]
    notes = set(ctx.notes) | {"designated"}
    if pair.get("target_doc_ids") and "<hrq>" in "".join(pair["target_doc_ids"]) and not ctx.hrq_doc:
        return [], unit_ids, notes | {"no_hrq_doc"}, []
    rows = [{"chunk_id": c["chunk_id"], "rank": i, "rrf_score": None, "bm25_rank": None, "vec_rank": None,
             "rerank_score": None} for i, c in enumerate(candidates(cur, pair, ctx)[: pair["top_k"]], 1)]
    return rows, unit_ids, notes | (set() if rows else {"no_candidates"}), []


B8_KIND = "tech_vs_hrq_req"
from interview_app.s0.lab.cfg import B8_TOP      # 요건마다 남길 이력서 항목 수 (설정 screening.b8_top)


def requirement_query(text: str, heading: str) -> str:
    """요건 청크 → 질의 글: 헤딩 이름 + '요건:' 줄 (구분·레벨 줄은 뺀다)."""
    import re
    m = re.search(r"요건:\s*([^\n]+)", text)
    name = heading.split(" ", 1)[1] if " " in heading else heading
    return f"{name} {m.group(1).strip() if m else ''}".strip()


def run_req_to_resume(cur, pair: dict, ctx: AppCtx, fields: list[str]) -> tuple[list[dict], list[int], set[str], list[dict]]:
    """B8 (11-07 14:01 계정주, 11-08 D27): 요건 → 이력서. 방향이 다른 짝과 반대다.
    질의 = 공고 레벨의 HRQ 요건 항목, 대상 = 이 지원 건의 이력서 항목(resume_text_units, application_id 안에서만).
    이력서 항목 범위 = tech_vs_hrq_req·resume_vs_hrq 짝의 질의 칸 합집합 (이력서 세션 선택, 11-08 보고).
    BM25(요건 글 ↔ 항목 요약/원문) ∥ 벡터(요건 청크 임베딩 ↔ 항목 임베딩) → RRF.
    resume_evidence = 요건 청크(순서), resume_similarity = (요건 청크, 이력서 항목) 상위 B8_TOP개."""
    from interview_app.s0.lab import requirements as reqmod
    notes = set(ctx.notes) | {"req_to_resume"}
    units = query_units(cur, ctx.application_id, fields)
    unit_ids = [u["unit_id"] for u in units]
    try:
        reqs, _ = reqmod.load(cur, ctx.posting_code)
    except LookupError:
        return [], unit_ids, notes | {"no_requirements"}, []
    if not units:
        return [], unit_ids, notes | {"no_query_unit"}, []
    rows, sims = [], []
    texts = [u["summary"] or u["original"] for u in units]
    for rank, r in enumerate(reqs, 1):
        cur.execute("SELECT heading, chunk_text, embedding IS NOT NULL, embed_model FROM v_search_chunks WHERE chunk_id=%s",
                    (r.chunk_id,))
        head, text, has_vec, model = cur.fetchone()
        q = requirement_query(text, head)
        bm = [units[i]["unit_id"] for i, _ in bm25_rank(q, texts)[:POOL]]
        if has_vec and all(u["has_vec"] for u in units) and {u["embed_model"] for u in units} == {model}:
            cur.execute("""SELECT u.unit_id FROM resume_text_units u, v_search_chunks c
                           WHERE c.chunk_id = %s AND u.unit_id = ANY(%s) ORDER BY u.embedding <=> c.embedding LIMIT %s""",
                        (r.chunk_id, unit_ids, POOL))
            vec, mode = [x[0] for x in cur.fetchall()], "pgvector"
        else:
            if has_vec or any(u["has_vec"] for u in units):
                notes.add("embed_model_mismatch_or_partial")
            notes.add("dense_standin")
            vec, mode = [units[i]["unit_id"] for i, _ in standin_dense_rank(q, texts)[:POOL]], "standin"
        fused = rrf([[str(x) for x in l] for l in (bm, vec) if l])
        bmr = {u: i for i, u in enumerate(bm, 1)}
        vr = {u: i for i, u in enumerate(vec, 1)}
        by_unit = {u["unit_id"]: u for u in units}
        rows.append({"chunk_id": r.chunk_id, "rank": rank, "rrf_score": None, "bm25_rank": None, "vec_rank": None,
                     "rerank_score": None})
        for uid_s, score in fused[:B8_TOP]:
            u = by_unit[int(uid_s)]
            sims.append({"unit_id": u["unit_id"], "field": u["field"], "ord": u["ord"], "chunk_id": r.chunk_id,
                         "bm25_rank": bmr.get(u["unit_id"]), "vec_rank": vr.get(u["unit_id"]), "dense_mode": mode,
                         "rerank_score": None, "rrf_score": score})
    return rows, unit_ids, notes, sims


def screening_pairs(cur) -> list[dict]:
    """확정(confirmed) 짝만. inactive(0014: 부서 탐색·1차 지원동기)와 proposed는 돌리지 않는다.
    11-07 15:52 A4: proposed였던 career_vs_project는 채택하지 않음(0011에서 지움)."""
    cur.execute("""SELECT query_kind, source_fields, target_doc_types, target_tiers, target_stage, target_secs,
                          filter_by, method, top_k, status, target_doc_ids, exclude_secs
                   FROM retrieval_pairs WHERE phase = 'screening' AND status = 'confirmed' ORDER BY query_kind""")
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def retrieve_for(conn, app_id: int, reranker=None) -> dict[str, list[dict]]:
    """한 지원 건의 1차 검색. 다시 실행하면 그 지원 건의 1차 근거·유사도를 지우고 새로 쓴다 (비활성 짝의 옛 결과도 지운다)."""
    out: dict[str, list[dict]] = {}
    with conn.transaction(), conn.cursor() as cur:
        ctx = app_context(cur, app_id)
        pairs = screening_pairs(cur)
        b8_fields = sorted({f for p in pairs if p["query_kind"] in (B8_KIND, "resume_vs_hrq") for f in p["source_fields"]})
        cur.execute("SELECT array_agg(query_kind) FROM retrieval_pairs WHERE phase = 'screening'")
        all_kinds = cur.fetchone()[0] or []
        cur.execute("DELETE FROM resume_evidence WHERE application_id = %s AND query_kind = ANY(%s)", (app_id, all_kinds))
        cur.execute("DELETE FROM resume_similarity WHERE application_id = %s AND query_kind = ANY(%s)", (app_id, all_kinds))
        for p in pairs:
            if p["query_kind"] == B8_KIND:
                rows, unit_ids, notes, sims = run_req_to_resume(cur, p, ctx, b8_fields)
            elif p["method"] == "hybrid":
                rows, unit_ids, notes, sims = run_hybrid(cur, p, ctx, reranker)
            else:
                rows, unit_ids, notes, sims = run_designated(cur, p, ctx)
            notes_l = sorted(notes)
            for r in rows or [None]:
                r = r or {"chunk_id": None, "rank": None, "rrf_score": None, "bm25_rank": None,
                          "vec_rank": None, "rerank_score": None}
                cur.execute("""INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank,
                                 rrf_score, bm25_rank, vec_rank, rerank_score, notes)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (app_id, p["query_kind"], unit_ids, r["chunk_id"], r["rank"], r["rrf_score"],
                             r["bm25_rank"], r["vec_rank"], r["rerank_score"], notes_l))
            for s in sims:
                cur.execute("""INSERT INTO resume_similarity (application_id, query_kind, unit_id, source_field, source_ord,
                                 chunk_id, bm25_rank, vec_rank, dense_mode, rerank_score, rrf_score)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (app_id, p["query_kind"], s["unit_id"], s["field"], s["ord"], s["chunk_id"],
                             s["bm25_rank"], s["vec_rank"], s["dense_mode"], s["rerank_score"], s.get("rrf_score")))
            out[p["query_kind"]] = [dict(r, notes=notes_l, sims=[s for s in sims if s["chunk_id"] == r["chunk_id"]])
                                    for r in rows] or [{"chunk_id": None, "notes": notes_l, "sims": []}]
    return out
