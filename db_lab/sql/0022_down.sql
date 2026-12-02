-- 0022 되돌리기: 기록 FK를 doc_chunks로 돌림(NOT VALID — 지금 doc_chunks에 없는 옛 판 청크를 가리키는 행은 검사하지 않음)
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['resume_evidence','resume_similarity','screening_labels','screening_similarity_opinions'] LOOP
    EXECUTE format('DROP TRIGGER %I ON %I', 'a_' || t || '_corpus_version', t);
    EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', t, t || '_version_with_chunk');
    EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', t, t || '_chunk_version_fkey');
    EXECUTE format('ALTER TABLE %I DROP COLUMN corpus_version', t);
    EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (chunk_id) REFERENCES doc_chunks(chunk_id) NOT VALID',
                   t, t || '_chunk_id_fkey');
  END LOOP;
END $$;
DROP FUNCTION fill_corpus_version();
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

DROP FUNCTION snapshot_corpus(text, text);
DROP TABLE chunk_versions;
DROP FUNCTION guard_chunk_versions();
DROP TABLE corpus_versions;
