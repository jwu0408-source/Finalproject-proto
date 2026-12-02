-- 11-08 12:19 계정주: 옛 HRQ s2([대체됨 11-08], 요건 항목 R1~Rn로 나눠 다시 씀)를 검색 대상에서 뺀다 (㉡)
-- retrieval_pairs.exclude_secs = 그 짝이 검색·근거로 쓰지 않는 섹션. 이력서 retrieve.py는 검색 필터에 같은 값을 쓴다.
-- 문서·청크는 그대로 적재한다(이력으로 남김).
ALTER TABLE retrieval_pairs ADD COLUMN exclude_secs text[];
UPDATE retrieval_pairs SET exclude_secs = '{s2}' WHERE query_kind IN ('resume_vs_hrq', 'tech_vs_hrq_req');

CREATE OR REPLACE FUNCTION guard_evidence_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  p retrieval_pairs%ROWTYPE;
  c record;
  fam text;
  hrq text;
BEGIN
  IF NEW.chunk_id IS NULL THEN          -- '근거 없음' 행
    RETURN NEW;
  END IF;
  SELECT * INTO p FROM retrieval_pairs WHERE query_kind = NEW.query_kind;
  SELECT ch.doc_id, d.tier, d.doc_type, d.stages, ch.sec INTO c
    FROM doc_chunks ch JOIN company_docs d USING (doc_id) WHERE ch.chunk_id = NEW.chunk_id;
  SELECT jp.job_family, jp.hrq_doc INTO fam, hrq
    FROM applications a JOIN job_postings jp USING (posting_code) WHERE a.application_id = NEW.application_id;
  IF NOT (c.tier = ANY (p.target_tiers))
     OR NOT (c.doc_type = ANY (p.target_doc_types))
     OR NOT (p.target_stage = ANY (c.stages))
     OR (p.target_secs IS NOT NULL AND NOT (c.sec = ANY (p.target_secs)))
     OR (p.exclude_secs IS NOT NULL AND c.sec = ANY (p.exclude_secs))
     OR (p.target_doc_ids IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM unnest(p.target_doc_ids) pat
            WHERE c.doc_id LIKE replace(replace(pat, '<dept>', fam), '<hrq>', coalesce(hrq, '')))) THEN
    RAISE EXCEPTION 'EVIDENCE_OUT_OF_SCOPE: % 은 % 짝의 대상이 아닙니다 (tier %, %, stages %)',
      NEW.chunk_id, NEW.query_kind, c.tier, c.doc_type, c.stages;
  END IF;
  RETURN NEW;
END $$;
