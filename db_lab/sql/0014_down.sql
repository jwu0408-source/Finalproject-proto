-- 0014 되돌리기 (새 짝 2개의 근거·유사도 행은 지워진다)
ALTER TABLE resume_similarity DROP COLUMN rrf_score;

CREATE OR REPLACE FUNCTION guard_evidence_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  p retrieval_pairs%ROWTYPE;
  c record;
  fam text;
BEGIN
  IF NEW.chunk_id IS NULL THEN          -- '근거 없음' 행
    RETURN NEW;
  END IF;
  SELECT * INTO p FROM retrieval_pairs WHERE query_kind = NEW.query_kind;
  SELECT ch.doc_id, d.tier, d.doc_type, d.stages, ch.sec INTO c
    FROM doc_chunks ch JOIN company_docs d USING (doc_id) WHERE ch.chunk_id = NEW.chunk_id;
  SELECT jp.job_family INTO fam
    FROM applications a JOIN job_postings jp USING (posting_code) WHERE a.application_id = NEW.application_id;
  IF NOT (c.tier = ANY (p.target_tiers))
     OR NOT (c.doc_type = ANY (p.target_doc_types))
     OR NOT (p.target_stage = ANY (c.stages))
     OR (p.target_secs IS NOT NULL AND NOT (c.sec = ANY (p.target_secs)))
     OR (p.target_doc_ids IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM unnest(p.target_doc_ids) pat WHERE c.doc_id LIKE replace(pat, '<dept>', fam))) THEN
    RAISE EXCEPTION 'EVIDENCE_OUT_OF_SCOPE: % 은 % 짝의 대상이 아닙니다 (tier %, %, stages %)',
      NEW.chunk_id, NEW.query_kind, c.tier, c.doc_type, c.stages;
  END IF;
  RETURN NEW;
END $$;

DELETE FROM resume_evidence   WHERE query_kind IN ('resume_vs_hrq','strength_vs_jdcheck');
DELETE FROM resume_similarity WHERE query_kind IN ('resume_vs_hrq','strength_vs_jdcheck');
DELETE FROM retrieval_pairs   WHERE query_kind IN ('resume_vs_hrq','strength_vs_jdcheck');
-- tech_vs_hrq_req 근거가 HRQ 청크면 옛 대상(JD)과 맞지 않으므로 지운다
DELETE FROM resume_evidence   e USING doc_chunks c
 WHERE e.query_kind = 'tech_vs_hrq_req' AND e.chunk_id = c.chunk_id AND c.doc_id LIKE 'HRQ-%';
DELETE FROM resume_similarity s USING doc_chunks c
 WHERE s.query_kind = 'tech_vs_hrq_req' AND s.chunk_id = c.chunk_id AND c.doc_id LIKE 'HRQ-%';
UPDATE retrieval_pairs SET target_doc_ids = '{CRT-JDC-<dept>}' WHERE query_kind = 'tech_vs_hrq_req';
UPDATE retrieval_pairs SET source_fields = '{tech_experience}' WHERE query_kind = 'tech_vs_incident';
UPDATE retrieval_pairs SET status = 'confirmed' WHERE status = 'inactive';
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_status_check;
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_status_check
  CHECK (status IN ('confirmed','proposed'));

DROP VIEW v_posting_requirements;
ALTER VIEW v_posting_jdc_requirements RENAME TO v_posting_requirements;

ALTER TABLE screening_evaluations DROP CONSTRAINT screening_evaluations_hold_reason;
ALTER TABLE screening_evaluations DROP COLUMN conclusion_reason, DROP COLUMN conclusion;
