-- 0007 되돌리기 (0006 상태로)
SET CONSTRAINTS ALL IMMEDIATE;   -- 짝 검사(DEFERRED)를 바로 끝내야 ALTER TABLE이 된다
DELETE FROM job_postings WHERE posting_code IN ('JP-AI-01','JP-AI-02','JP-FE-01','JP-EMB-01','JP-DATA-01')
  AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.posting_code = job_postings.posting_code);

CREATE OR REPLACE FUNCTION guard_evidence_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  p retrieval_pairs%ROWTYPE;
  c record;
BEGIN
  IF NEW.chunk_id IS NULL THEN
    RETURN NEW;
  END IF;
  SELECT * INTO p FROM retrieval_pairs WHERE query_kind = NEW.query_kind;
  SELECT d.tier, d.doc_type, d.stages, ch.sec INTO c
    FROM doc_chunks ch JOIN company_docs d USING (doc_id) WHERE ch.chunk_id = NEW.chunk_id;
  IF NOT (c.tier = ANY (p.target_tiers))
     OR NOT (c.doc_type = ANY (p.target_doc_types))
     OR NOT (p.target_stage = ANY (c.stages))
     OR (p.target_secs IS NOT NULL AND NOT (c.sec = ANY (p.target_secs))) THEN
    RAISE EXCEPTION 'EVIDENCE_OUT_OF_SCOPE: % 은 % 짝의 대상이 아닙니다 (tier %, %, stages %)',
      NEW.chunk_id, NEW.query_kind, c.tier, c.doc_type, c.stages;
  END IF;
  RETURN NEW;
END $$;

DELETE FROM screening_dept_matches WHERE source = 'incident';
ALTER TABLE screening_dept_matches DROP CONSTRAINT screening_dept_matches_pkey;
ALTER TABLE screening_dept_matches DROP COLUMN source;
ALTER TABLE screening_dept_matches ADD PRIMARY KEY (evaluation_id, dept);

DELETE FROM resume_evidence   WHERE query_kind IN ('tech_vs_incident','motivation_vs_talent','motivation_vs_jdcheck','dept_scan_project','dept_scan_incident');
DELETE FROM resume_similarity WHERE query_kind IN ('tech_vs_incident','motivation_vs_talent','motivation_vs_jdcheck','dept_scan_project','dept_scan_incident');
DELETE FROM retrieval_pairs   WHERE query_kind IN ('tech_vs_incident','motivation_vs_talent','motivation_vs_jdcheck','dept_scan_project','dept_scan_incident');
INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_types, target_tiers, target_stage, target_secs, filter_by, method, top_k, phase, status) VALUES
 ('motivation_vs_hrq', '{motivation,tech_experience}', '{criteria}', '{0}', '1차', '{s3}', '{}', 'designated', 1, 'screening', 'confirmed'),
 ('dept_scan', '{project,tech_experience,career_duty,skills}', '{project,incident}', '{3}', '1차', NULL, '{level}', 'hybrid', 10, 'screening', 'confirmed');
UPDATE retrieval_pairs SET target_doc_types = '{project,incident}' WHERE query_kind = 'tech_vs_project';
UPDATE retrieval_pairs SET target_secs = '{s2}', top_k = 1 WHERE query_kind = 'tech_vs_hrq_req';
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_designated_target;
ALTER TABLE retrieval_pairs DROP COLUMN target_doc_ids;
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_check1 CHECK ((method = 'designated') = (target_secs IS NOT NULL));

DELETE FROM screening_labels WHERE kind = 'required';
ALTER TABLE screening_labels DROP CONSTRAINT screening_labels_kind_check;
ALTER TABLE screening_labels ADD CONSTRAINT screening_labels_kind_check CHECK (kind IN ('core','experience','preferred'));
DROP VIEW v_posting_requirements;

DROP VIEW v_search_chunks;
CREATE VIEW v_search_chunks AS
SELECT c.chunk_id, c.doc_id, d.doc_type, d.tier, d.stages, d.disclosure, d.status,
       c.sec, c.heading, c.topic, c.dept, c.level, c.ct_band, c.related, c.forbid,
       c.chunk_text, c.embed_text, c.embedding, c.embed_model
FROM doc_chunks c JOIN company_docs d USING (doc_id)
WHERE d.is_active;
DROP VIEW v_incident_missing_public;
DROP TRIGGER company_docs_paired_check ON company_docs;
DROP FUNCTION guard_paired_doc();
DELETE FROM company_docs WHERE paired_doc IS NOT NULL;
ALTER TABLE company_docs DROP COLUMN paired_doc;
DROP FUNCTION needs_onprem(integer);
