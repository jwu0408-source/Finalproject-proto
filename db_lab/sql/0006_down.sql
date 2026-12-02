-- 0006 초안 되돌림
DROP TABLE IF EXISTS screening_dept_matches;
DROP TABLE IF EXISTS screening_similarity_opinions;
DROP TABLE IF EXISTS resume_similarity;
DROP TABLE IF EXISTS screening_labels;
ALTER TABLE screening_evaluations DROP COLUMN IF EXISTS opinion, DROP COLUMN IF EXISTS issues, DROP COLUMN IF EXISTS dept_opinion;
DELETE FROM screening_evaluations WHERE rubric_id = 'SCR-HRQ';
DELETE FROM rubrics WHERE rubric_id = 'SCR-HRQ';

ALTER TABLE resume_evidence DROP COLUMN IF EXISTS rerank_score, DROP COLUMN IF EXISTS notes;
DELETE FROM resume_evidence WHERE query_kind IN ('tech_vs_hrq_req','dept_scan');
DELETE FROM retrieval_pairs WHERE query_kind IN ('tech_vs_hrq_req','dept_scan');
UPDATE retrieval_pairs SET source_fields = '{motivation}'  WHERE query_kind = 'motivation_vs_hrq';
UPDATE retrieval_pairs SET source_fields = '{career_duty}' WHERE query_kind = 'career_vs_project';

DELETE FROM resume_text_units WHERE source_field = 'skills';
ALTER TABLE resume_text_units DROP CONSTRAINT resume_text_units_source_field_check;
ALTER TABLE resume_text_units ADD CONSTRAINT resume_text_units_source_field_check CHECK (source_field IN
  ('career_duty','project','motivation','tech_experience','aspiration','personality'));
