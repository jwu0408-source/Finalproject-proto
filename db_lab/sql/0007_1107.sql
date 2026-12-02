-- DB TRD 11-07 — 계정주 11-07 결정 반영 (11:57 메시지 기준)
-- 0006(이력서 세션 초안, 11-06 18:30 합침)은 PC에 이미 올라갔을 수 있어 고치지 않고, 바뀐 것은 모두 여기서 한다.
--   A1 tier 0 통일·라우팅: 허용값 0~3 그대로. 온프레미스 판정 = tier IN (1,2) 또는 tier NULL
--   A2 장애 회고 3′: 공개판(tier 3) ↔ 상세판(tier 2) 연결 칸 paired_doc (코퍼스 META 이름 그대로)
--   A3 요건 목록 = JD 요구역량 체크리스트: 신입·주니어 = '필수', 시니어 = '필수' + '우대'
--   A4 인재상 = TAL-02 (합격 후 HyDE, 1차 지원동기)
--   B  a: tech_vs_hrq_req → 공고 직무의 JD(CRT-JDC-<dept>)   b: 지원동기 → TAL-02 + 공고 직무의 JD
--      G: 프로젝트와 장애 회고 공개판을 따로 검색 (각 상위 3), 부서 탐색도 나눔

-- ─── A1. 라우팅 판정 한 곳 ────────────────────────────────────
-- 'tier <= 2' 비교식 금지 (tier 0이 온프레미스로 가는 오류). tier를 모르면(NULL) 안전하게 온프레미스.
CREATE FUNCTION needs_onprem(t integer) RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
  SELECT t IS NULL OR t IN (1,2)
$$;

-- ─── A2. 장애 회고 공개판 ↔ 상세판 ─────────────────────────────
ALTER TABLE company_docs
    ADD COLUMN paired_doc text UNIQUE
        REFERENCES company_docs (doc_id) DEFERRABLE INITIALLY DEFERRED,   -- --replace로 상세판을 다시 넣는 동안 허용
    ADD CONSTRAINT company_docs_paired_only_public_incident
        CHECK (paired_doc IS NULL OR (doc_type = 'incident' AND tier = 3)),
    ADD CONSTRAINT company_docs_public_incident_has_pair
        CHECK (NOT (doc_type = 'incident' AND tier = 3) OR paired_doc IS NOT NULL),
    ADD CONSTRAINT company_docs_paired_not_self
        CHECK (paired_doc IS DISTINCT FROM doc_id);

-- 짝은 상세판(incident, tier 2)이어야 한다 (행 사이 검사라 트리거, 커밋 때 확인)
CREATE FUNCTION guard_paired_doc() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.paired_doc IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM company_docs WHERE doc_id = NEW.paired_doc AND doc_type = 'incident' AND tier = 2) THEN
    RAISE EXCEPTION 'PAIRED_DOC_INVALID: % 의 paired_doc % 은 장애 회고 상세판(incident, tier 2)이 아닙니다',
      NEW.doc_id, NEW.paired_doc;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER company_docs_paired_check AFTER INSERT OR UPDATE ON company_docs
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION guard_paired_doc();

-- 상세판이 있으면 공개판이 반드시 있어야 한다. 06·06b가 다른 파일이라 제약 대신 뷰로 검사 (load_docs가 보고, 테스트가 0건 확인)
CREATE VIEW v_incident_missing_public AS
SELECT d.doc_id
FROM company_docs d
WHERE d.doc_type = 'incident' AND d.tier = 2 AND d.is_active
  AND NOT EXISTS (SELECT 1 FROM company_docs p WHERE p.paired_doc = d.doc_id AND p.is_active);

-- 검색 뷰에 라우팅·짝 칸을 덧붙인다 (기존 칸 순서 그대로, 끝에 추가)
CREATE OR REPLACE VIEW v_search_chunks AS
SELECT c.chunk_id, c.doc_id, d.doc_type, d.tier, d.stages, d.disclosure, d.status,
       c.sec, c.heading, c.topic, c.dept, c.level, c.ct_band, c.related, c.forbid,
       c.chunk_text, c.embed_text, c.embedding, c.embed_model,
       needs_onprem(d.tier) AS onprem, d.paired_doc
FROM doc_chunks c JOIN company_docs d USING (doc_id)
WHERE d.is_active;

-- ─── A3. 공고별 1차 요건 = JD 요구역량 체크리스트 ────────────────
-- CRT-JDC-<직군>의 항목(형식 B 섹션)마다 본문 '- 구분: 필수|우대'를 읽는다.
CREATE VIEW v_posting_requirements AS
SELECT p.posting_code, p.job_family, p.career_level,
       c.chunk_id, c.doc_id, c.sec AS requirement_id, c.heading,
       CASE substring(c.chunk_text FROM '구분:\s*(필수|우대)') WHEN '필수' THEN 'required' ELSE 'preferred' END AS kind
FROM job_postings p
JOIN v_search_chunks c ON c.doc_id = 'CRT-JDC-' || p.job_family
WHERE substring(c.chunk_text FROM '구분:\s*(필수|우대)') = '필수'
   OR (p.career_level = '시니어' AND substring(c.chunk_text FROM '구분:\s*(필수|우대)') = '우대');

-- 라벨의 요건 종류에 JD 값 추가 (core·experience는 HRQ s2 시절 값. 이력서 세션 코드가 바뀐 뒤 정리)
ALTER TABLE screening_labels DROP CONSTRAINT screening_labels_kind_check;
ALTER TABLE screening_labels ADD CONSTRAINT screening_labels_kind_check
    CHECK (kind IN ('required','preferred','core','experience'));

-- ─── B. 검색 짝 ──────────────────────────────────────────────
-- 문서 지정 칸: ID 패턴(LIKE), '<dept>' = 공고 직군. 이력서 세션 retrieve.py가 읽는다.
ALTER TABLE retrieval_pairs ADD COLUMN target_doc_ids text[];
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_check1;          -- (designated) = (target_secs 있음)
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_designated_target
    CHECK (method <> 'designated' OR target_secs IS NOT NULL OR target_doc_ids IS NOT NULL);

-- a. 기술수행 ↔ 공고 직무의 JD 항목 (이름은 이력서 세션 코드 호환 때문에 그대로)
UPDATE retrieval_pairs SET target_doc_ids = '{CRT-JDC-<dept>}', target_secs = NULL, top_k = 30
 WHERE query_kind = 'tech_vs_hrq_req';
-- b. 지원동기 ↔ TAL-02 + 공고 직무의 JD (지원동기만)
DELETE FROM resume_evidence   WHERE query_kind = 'motivation_vs_hrq';
DELETE FROM resume_similarity WHERE query_kind = 'motivation_vs_hrq';
DELETE FROM retrieval_pairs   WHERE query_kind = 'motivation_vs_hrq';
-- G. 프로젝트 / 장애 회고 공개판 분리
UPDATE retrieval_pairs SET target_doc_types = '{project}' WHERE query_kind = 'tech_vs_project';
DELETE FROM resume_evidence   WHERE query_kind = 'dept_scan';
DELETE FROM resume_similarity WHERE query_kind = 'dept_scan';
DELETE FROM retrieval_pairs   WHERE query_kind = 'dept_scan';
-- A4. 합격 후 HyDE = TAL-02
UPDATE retrieval_pairs SET target_doc_ids = '{TAL-02}' WHERE query_kind = 'hyde_talent';

INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_types, target_tiers, target_stage, target_secs, target_doc_ids,
  filter_by, method, top_k, phase, status) VALUES
 ('tech_vs_incident',      '{tech_experience}', '{incident}', '{3}', '1차', NULL, NULL,
  '{dept,level}', 'hybrid', 3, 'screening', 'confirmed'),
 ('motivation_vs_talent',  '{motivation}', '{talent}',   '{0}', '1차', NULL, '{TAL-02}',
  '{}', 'designated', 20, 'screening', 'confirmed'),
 ('motivation_vs_jdcheck', '{motivation}', '{criteria}', '{0}', '1차', NULL, '{CRT-JDC-<dept>}',
  '{}', 'hybrid', 3, 'screening', 'confirmed'),
 ('dept_scan_project',  '{project,tech_experience,career_duty,skills}', '{project}',  '{3}', '1차', NULL, NULL,
  '{level}', 'hybrid', 10, 'screening', 'confirmed'),
 ('dept_scan_incident', '{project,tech_experience,career_duty,skills}', '{incident}', '{3}', '1차', NULL, NULL,
  '{level}', 'hybrid', 10, 'screening', 'confirmed');

-- 부서 탐색 결과도 프로젝트·장애 회고로 나눈다
ALTER TABLE screening_dept_matches
    ADD COLUMN source text NOT NULL DEFAULT 'project' CHECK (source IN ('project','incident'));
ALTER TABLE screening_dept_matches ALTER COLUMN source DROP DEFAULT;
ALTER TABLE screening_dept_matches DROP CONSTRAINT screening_dept_matches_pkey;
ALTER TABLE screening_dept_matches ADD PRIMARY KEY (evaluation_id, source, dept);

-- 근거 범위 트리거에 문서 지정(target_doc_ids, <dept> 치환) 검사를 더한다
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

-- ─── E. 공고 추가 (DB-12 닫음, 11-07 11:58) ────────────────────
-- 9개 공고에서 언어 {python}·{java}·{python,java} 각 3, 구간 신입·주니어·시니어 각 3, 직군마다 1개 이상.
-- 코드는 이력서 세션 요청(postings_request.sql)과 같게 두고 언어·구간만 고르게 맞춘다. 그쪽 값으로 먼저 넣었어도 덮어쓴다.
INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months, max_relevant_months,
                          required_langs, topic, hrq_doc) VALUES
 ('JP-AI-01',   'AI',   'AI 모델 개발 (판독 보조)',  '주니어', 24, 59,   '{python}',      'MED', 'HRQ-AI-MED'),
 ('JP-AI-02',   'AI',   '알고리즘 개발 (드론 경로)', '시니어', 60, NULL, '{python,java}', 'DRN', 'HRQ-AI-DRN'),
 ('JP-FE-01',   'FE',   '예매 화면 개발',            '신입',    0, 23,   '{java}',        'TKT', 'HRQ-FE-TKT'),
 ('JP-EMB-01',  'EMB',  '드론 기체 소프트웨어',      '시니어', 60, NULL, '{python,java}', 'DRN', 'HRQ-EMB-DRN'),
 ('JP-DATA-01', 'DATA', '정산 데이터 정리',          '주니어', 24, 59,   '{java}',        'TKT', 'HRQ-DATA-TKT')
ON CONFLICT (posting_code) DO UPDATE SET
  job_family = EXCLUDED.job_family, title = EXCLUDED.title, career_level = EXCLUDED.career_level,
  min_relevant_months = EXCLUDED.min_relevant_months, max_relevant_months = EXCLUDED.max_relevant_months,
  required_langs = EXCLUDED.required_langs, topic = EXCLUDED.topic, hrq_doc = EXCLUDED.hrq_doc;
