-- 11-10 실험실 세션 요청 0절 + 계정주 선택(13:5x): 코퍼스 판 관리
--   판 보관 표를 따로 둔다(chunk_versions, 고치지 않고 쌓기만). 검색은 지금처럼 doc_chunks(활성 판).
--   1차·(앞으로) 화상 기록의 근거는 (판, 청크 ID)로 chunk_versions를 가리킨다 → 재적재해도 기록 FK가 깨지지 않음.
--   load_docs --corpus-version <판> 이 적재 뒤 doc_chunks 전체를 그 판으로 찍어 두고 활성으로 바꾼다.
--   기록 표의 corpus_version을 비워 넣으면 트리거가 활성 판으로 채운다(이력서 세션 코드 변경 최소화).

CREATE TABLE corpus_versions (
  corpus_version text PRIMARY KEY CHECK (corpus_version ~ '^[0-9A-Za-z._-]+$'),
  is_active      boolean NOT NULL DEFAULT false,
  loaded_at      timestamptz NOT NULL DEFAULT now(),
  chunk_count    integer NOT NULL DEFAULT 0,
  note           text
);
CREATE UNIQUE INDEX corpus_versions_one_active ON corpus_versions (is_active) WHERE is_active;

CREATE TABLE chunk_versions (
  corpus_version text NOT NULL REFERENCES corpus_versions,
  chunk_id       text NOT NULL,
  doc_id         text NOT NULL,
  doc_type       text NOT NULL,
  tier           smallint,
  stages         text[] NOT NULL,
  disclosure     text,
  sec            text,
  heading        text,
  chunk_text     text NOT NULL,
  PRIMARY KEY (corpus_version, chunk_id)
);
CREATE INDEX chunk_versions_doc ON chunk_versions (corpus_version, doc_id);

CREATE FUNCTION guard_chunk_versions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'CHUNK_VERSION_IMMUTABLE: 판 보관 표는 고치거나 지우지 않습니다 (새 판으로 적재)';
END $$;
CREATE TRIGGER chunk_versions_immutable BEFORE UPDATE OR DELETE ON chunk_versions
  FOR EACH ROW EXECUTE FUNCTION guard_chunk_versions();

-- 지금 doc_chunks 전체를 첫 판으로 찍음 (PC에 적재된 코퍼스가 무엇이든 그대로 보관)
CREATE FUNCTION snapshot_corpus(ver text, why text) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
  IF EXISTS (SELECT 1 FROM corpus_versions WHERE corpus_version = ver) THEN
    RAISE EXCEPTION 'CORPUS_VERSION_EXISTS: 판 % 은 이미 있습니다 (판 이름을 새로 정하세요)', ver;
  END IF;
  INSERT INTO corpus_versions (corpus_version, note) VALUES (ver, why);
  INSERT INTO chunk_versions (corpus_version, chunk_id, doc_id, doc_type, tier, stages, disclosure, sec, heading, chunk_text)
  SELECT ver, c.chunk_id, c.doc_id, d.doc_type, d.tier, d.stages, d.disclosure, c.sec, c.heading, c.chunk_text
  FROM doc_chunks c JOIN company_docs d USING (doc_id);
  GET DIAGNOSTICS n = ROW_COUNT;
  UPDATE corpus_versions SET is_active = false WHERE is_active;
  UPDATE corpus_versions SET is_active = true, chunk_count = n WHERE corpus_version = ver;
  RETURN n;
END $$;
SELECT snapshot_corpus('pre0022', '0022 이전에 적재된 코퍼스 (판 이름 없이 들어온 것)');

-- 근거를 가리키는 1차 기록 4개: doc_chunks FK → (판, 청크) FK
CREATE FUNCTION fill_corpus_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE act text;
BEGIN
  IF NEW.chunk_id IS NULL THEN
    RETURN NEW;
  END IF;
  SELECT corpus_version INTO act FROM corpus_versions WHERE is_active;
  IF NEW.corpus_version IS NULL THEN
    NEW.corpus_version := act;
  ELSIF NEW.corpus_version IS DISTINCT FROM act THEN
    RAISE EXCEPTION 'CORPUS_NOT_ACTIVE: 새 기록은 활성 판(%)의 청크만 가리킵니다 (받은 판 %)', act, NEW.corpus_version;
  END IF;
  RETURN NEW;
END $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['resume_evidence','resume_similarity','screening_labels','screening_similarity_opinions'] LOOP
    EXECUTE format('ALTER TABLE %I ADD COLUMN corpus_version text', t);
    EXECUTE format('UPDATE %I SET corpus_version = ''pre0022'' WHERE chunk_id IS NOT NULL', t);
    EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', t, t || '_chunk_id_fkey');
    EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (corpus_version, chunk_id) REFERENCES chunk_versions',
                   t, t || '_chunk_version_fkey');
    EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I CHECK ((chunk_id IS NULL) = (corpus_version IS NULL))',
                   t, t || '_version_with_chunk');
    -- 근거 범위 트리거(resume_evidence·resume_similarity, 이름이 *_scope)보다 먼저 돌도록 이름 앞에 a_
    EXECUTE format('CREATE TRIGGER %I BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION fill_corpus_version()',
                   'a_' || t || '_corpus_version', t);
  END LOOP;
END $$;

-- 근거 범위 트리거: 판 보관 표에서 tier·종류·stages를 읽음 (내용은 0015와 같음)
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
  SELECT v.doc_id, v.tier, v.doc_type, v.stages, v.sec INTO c
    FROM chunk_versions v WHERE v.corpus_version = NEW.corpus_version AND v.chunk_id = NEW.chunk_id;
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
