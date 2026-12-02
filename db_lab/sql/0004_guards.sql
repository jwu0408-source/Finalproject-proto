-- DB TRD 11-06 v0.2 보강 (18시 계정주 결정)
-- 1) 검색 근거는 그 검색 짝이 허용한 문서에서만: tier · doc_type · stage가 짝 정의 밖이면 거부
--    → 1차(외부 LLM) 근거에 기밀(tier 1·2) 청크가 들어갈 수 없다
-- 2) 공고 경력 구간 이름 = 최소 관련 경력이 속한 구간 (신입 <24, 주니어 24~59, 시니어 ≥60개월)

CREATE FUNCTION guard_evidence_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  p retrieval_pairs%ROWTYPE;
  c record;
BEGIN
  IF NEW.chunk_id IS NULL THEN          -- '근거 없음' 행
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
CREATE TRIGGER resume_evidence_scope BEFORE INSERT OR UPDATE ON resume_evidence
  FOR EACH ROW EXECUTE FUNCTION guard_evidence_scope();

ALTER TABLE job_postings ADD CONSTRAINT job_postings_band_matches_min CHECK (
  career_level = CASE WHEN min_relevant_months < 24 THEN '신입'
                      WHEN min_relevant_months < 60 THEN '주니어'
                      ELSE '시니어' END);
