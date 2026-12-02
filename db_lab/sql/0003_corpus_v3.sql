-- DB TRD 11-06 v0.2 — corpus_v3(진짜 셋 16개 파일)에 맞춘 변경
-- 계정주 결정 (11-06 17시):
--   공용 기준 문서 tier = 0 (코퍼스 값 그대로, 변환 없음)
--   1차 검색 짝: 프로젝트·기술수행 → PUB + PRJ-*-3 (tier 3), 지원동기 → 공고의 HRQ '비기술 요구' 섹션 (지정 검색)
--   합격 후 HyDE → TAL-01, 장애 회고(INC, tier 2)는 1차에서 빠짐
--   언어 규칙 = 결정 6 (공고 {python}·{java}·{python,java}, 지원자는 공고 언어 전부 보유)
--   13·14(형식 B)는 그대로 받음: 헤딩 ID = 섹션 ID, topic·related는 청크 단위, stages 없으면 2차
--   경력 구간 신입 <24, 주니어 24~59, 시니어 ≥60개월 / SQL로 못 정하면 '면접관 확인' / 1차 점수 없음

-- ─────────────────────────────────────────────────────────────
-- A. 공고: 경력 구간 이름, 사업부, 연결 인력 요청서
-- ─────────────────────────────────────────────────────────────
ALTER TABLE job_postings DROP CONSTRAINT job_postings_career_level_check;
UPDATE job_postings SET career_level = '시니어' WHERE career_level = '경력';
ALTER TABLE job_postings ADD CONSTRAINT job_postings_career_level_check
    CHECK (career_level IN ('신입','주니어','시니어'));
ALTER TABLE job_postings
    ADD COLUMN topic   text CHECK (topic IN ('MED','DRN','TKT','COMMON')),   -- 사업부 (PUB·PRJ 검색 필터)
    ADD COLUMN hrq_doc text;                                                  -- 지원동기 지정 검색 키 (HRQ-…)

-- 경력 구간 (GDE-01 s2, 11-06 결정 5). 관련(IT) 경력 개월로만 정한다
CREATE FUNCTION career_band(months integer) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN months IS NULL THEN NULL
              WHEN months < 24 THEN '신입'
              WHEN months < 60 THEN '주니어'
              ELSE '시니어' END
$$;

-- ─────────────────────────────────────────────────────────────
-- B. 하드 필터: 언어 ⊇, 경력은 pass / fail / review(면접관 확인)
-- ─────────────────────────────────────────────────────────────
DROP VIEW v_hard_filter;
DROP VIEW v_relevant_months;

CREATE VIEW v_relevant_months AS
SELECT a.application_id,
       COALESCE(sum(c.months) FILTER (WHERE c.is_relevant), 0)::int          AS relevant_months,
       COALESCE(sum(c.months), 0)::int                                         AS total_months,
       count(*) FILTER (WHERE c.ord IS NOT NULL AND c.is_relevant IS NULL)     AS unjudged_careers,
       COALESCE(sum(c.months) FILTER (WHERE c.is_relevant IS NULL), 0)::int   AS unjudged_months
FROM applications a
JOIN resumes r ON r.application_id = a.application_id
LEFT JOIN resume_careers c ON c.resume_id = r.resume_id
GROUP BY a.application_id;

-- 경력 판정: 미판정 경력을 모두 빼도(lo) 통과면 pass, 모두 넣어도(hi) 안 되면 fail, 그 사이는 review
CREATE VIEW v_hard_filter AS
WITH b AS (
  SELECT a.application_id, a.posting_code, p.required_langs, l.langs,
         p.min_relevant_months AS mn, p.max_relevant_months AS mx,
         m.relevant_months AS lo, m.relevant_months + m.unjudged_months AS hi,
         m.relevant_months, m.total_months, m.unjudged_careers, m.unjudged_months
  FROM applications a
  JOIN job_postings p             ON p.posting_code = a.posting_code
  JOIN v_applicant_coding_langs l ON l.application_id = a.application_id
  JOIN v_relevant_months m        ON m.application_id = a.application_id
)
SELECT application_id, posting_code, required_langs, langs,
       (langs @> required_langs)                                  AS lang_ok,      -- 공고 언어 전부 보유
       relevant_months, total_months, unjudged_careers, unjudged_months,
       CASE WHEN hi < mn OR (mx IS NOT NULL AND lo > mx)           THEN 'fail'
            WHEN lo >= mn AND (mx IS NULL OR hi <= mx)             THEN 'pass'
            ELSE 'review' END                                      AS months_status,
       CASE WHEN unjudged_months = 0 THEN career_band(lo) END      AS career_band  -- 미판정 있으면 NULL(면접관 확인)
FROM b;

-- passed NULL = 면접관 확인
ALTER TABLE screening_filters ALTER COLUMN passed DROP NOT NULL;

-- 1차는 점수 없음 (요건별 라벨 + 근거 인용만, 상충 #1 닫음)
ALTER TABLE screening_evaluations DROP COLUMN score;

-- 한글 언어 표기 (GDE-01 s3)
INSERT INTO skill_aliases (alias, skill_id)
SELECT a, (SELECT skill_id FROM skills WHERE name = n)
FROM (VALUES ('파이썬','Python'), ('자바','Java')) v(a, n)
ON CONFLICT (alias) DO NOTHING;

-- ─────────────────────────────────────────────────────────────
-- C. 회사 문서 / 청크 (META_SPEC v0.3, 형식 A·B)
--    아직 적재된 문서가 없으므로 다시 만든다. resume_evidence의 FK는 아래에서 다시 건다
-- ─────────────────────────────────────────────────────────────
DROP TABLE doc_chunks CASCADE;
DROP TABLE company_docs CASCADE;

CREATE TABLE company_docs (
    doc_id       text PRIMARY KEY,                       -- PRJ-MED-3, PUB-01, HRQ-BE-TKT, CRT-JDC-BE …
    doc_type     text NOT NULL CHECK (doc_type IN ('project','incident','open_issue','test_result',
                                                   'research','unit_code','criteria','notice','talent')),
    title        text NOT NULL,
    tier         smallint NOT NULL CHECK (tier IN (0,1,2,3)),
    topic        text NOT NULL CHECK (topic IN ('MED','DRN','TKT','COMMON')),  -- 형식 B에서 섹션마다 다르면 COMMON
    disclosure   text NOT NULL CHECK (disclosure IN ('public','abstract','internal')),
    status       text CHECK (status IN ('done','ongoing','resolved','unresolved')),
    stages       text[] NOT NULL CHECK (cardinality(stages) >= 1 AND stages <@ ARRAY['1차','2차']::text[]),
    source_file  text NOT NULL,
    raw_text     text NOT NULL,
    meta         jsonb NOT NULL DEFAULT '{}',            -- stages_default 등 적재 기록
    version      integer NOT NULL DEFAULT 1,
    is_active    boolean NOT NULL DEFAULT true,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    -- tier 0 = 공용 기준 문서 4종
    CHECK ((tier = 0) = (doc_type IN ('criteria','talent','unit_code','notice'))),
    -- 공개 수준
    CHECK ((tier IN (0,3)) = (disclosure = 'public')),
    -- tier 3은 공개 프로젝트만 (PRJ-*-3, PUB-*)
    CHECK (tier <> 3 OR doc_type = 'project'),
    -- 상태: tier 0은 없음, 나머지는 필수
    CHECK ((tier = 0) = (status IS NULL)),
    CHECK (doc_type <> 'incident'   OR status = 'resolved'),
    CHECK (doc_type <> 'open_issue' OR status = 'unresolved'),
    -- 장애·미해결 과제는 기밀 (tier 1·2)
    CHECK (doc_type NOT IN ('incident','open_issue') OR tier IN (1,2)),
    -- 기밀 문서는 1차(외부 LLM)에 쓰지 않는다
    CHECK (NOT (tier IN (1,2) AND '1차' = ANY (stages)))
);

CREATE TABLE doc_chunks (
    chunk_id     text PRIMARY KEY,                       -- doc_id || '#' || sec
    doc_id       text NOT NULL REFERENCES company_docs ON DELETE CASCADE,
    ord          smallint NOT NULL,
    sec          text NOT NULL,                          -- 형식 A: s1·ov / 형식 B: 헤딩 ID (JDC-BE-01, UNT-A01)
    heading      text NOT NULL,
    topic        text NOT NULL CHECK (topic IN ('MED','DRN','TKT','COMMON')),
    dept         text[] NOT NULL CHECK (cardinality(dept) >= 1
                                        AND dept <@ ARRAY['AI','BE','FE','EMB','DATA']::text[]),
    level        text[] NOT NULL CHECK (cardinality(level) >= 1
                                        AND level <@ ARRAY['신입','주니어','시니어']::text[]),
    ct_band      text NOT NULL CHECK (ct_band IN ('하','중','상')),
    related      text[] NOT NULL DEFAULT '{}',
    forbid       text[] NOT NULL DEFAULT '{}',           -- tier 1·2 섹션 필수 (트리거)
    chunk_text   text NOT NULL,                          -- LLM·BM25용 본문 (meta·forbid 줄 제외)
    embed_text   text NOT NULL,                          -- 문서 제목 + 헤딩 머리말 + 본문
    embedding    vector(1024),
    embed_model  text,
    UNIQUE (doc_id, sec),
    UNIQUE (doc_id, ord),
    CHECK (embedding IS NULL OR embed_model IS NOT NULL)
);
CREATE INDEX doc_chunks_hnsw  ON doc_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX doc_chunks_doc   ON doc_chunks (doc_id);
CREATE INDEX doc_chunks_dept  ON doc_chunks USING gin (dept);
CREATE INDEX doc_chunks_level ON doc_chunks USING gin (level);

-- tier 1·2 섹션은 forbid 줄이 있어야 한다 (RAG-17, 질문 생성 시 고유명 차단)
CREATE FUNCTION guard_chunk_forbid() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF cardinality(NEW.forbid) = 0 AND EXISTS (
       SELECT 1 FROM company_docs WHERE doc_id = NEW.doc_id AND tier IN (1,2)) THEN
    RAISE EXCEPTION 'FORBID_MISSING: % 은 tier 1·2 섹션인데 forbid가 없습니다', NEW.chunk_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER doc_chunks_forbid BEFORE INSERT OR UPDATE ON doc_chunks
  FOR EACH ROW EXECUTE FUNCTION guard_chunk_forbid();

ALTER TABLE resume_evidence
    ADD CONSTRAINT resume_evidence_chunk_id_fkey FOREIGN KEY (chunk_id) REFERENCES doc_chunks;

-- 검색 코드(exp/search.py)가 보는 한 곳: 문서 속성과 청크 속성을 합친 뷰
CREATE VIEW v_search_chunks AS
SELECT c.chunk_id, c.doc_id, d.doc_type, d.tier, d.stages, d.disclosure, d.status,
       c.sec, c.heading, c.topic, c.dept, c.level, c.ct_band, c.related, c.forbid,
       c.chunk_text, c.embed_text, c.embedding, c.embed_model
FROM doc_chunks c JOIN company_docs d USING (doc_id)
WHERE d.is_active;

-- ─────────────────────────────────────────────────────────────
-- D. 검색 짝 (11-06 17시 결정)
-- ─────────────────────────────────────────────────────────────
ALTER TABLE resume_evidence DROP CONSTRAINT resume_evidence_query_kind_fkey;
DROP TABLE retrieval_pairs;

CREATE TABLE retrieval_pairs (
    query_kind        text PRIMARY KEY,
    source_fields     text[] NOT NULL,
    target_doc_types  text[] NOT NULL,
    target_tiers      smallint[] NOT NULL,
    target_stage      text NOT NULL CHECK (target_stage IN ('1차','2차')),
    target_secs       text[],                      -- 지정 검색에서 볼 섹션 (HRQ s3 = 비기술 요구)
    filter_by         text[] NOT NULL DEFAULT '{}' CHECK (filter_by <@ ARRAY['dept','level','topic']::text[]),
    method            text NOT NULL CHECK (method IN ('hybrid','hyde','designated')),
    top_k             smallint NOT NULL DEFAULT 3,
    phase             text NOT NULL CHECK (phase IN ('screening','post_pass')),
    status            text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed','proposed')),
    -- 1차(screening) 짝은 tier 0·3만 (외부 LLM 경로)
    CHECK (phase <> 'screening' OR target_tiers <@ ARRAY[0,3]::smallint[]),
    -- 지정 검색은 섹션을 정해야 한다
    CHECK ((method = 'designated') = (target_secs IS NOT NULL))
);
ALTER TABLE resume_evidence
    ADD CONSTRAINT resume_evidence_query_kind_fkey FOREIGN KEY (query_kind) REFERENCES retrieval_pairs;

-- dept = 공고 직군, level = 지원자 career_band, 지정 검색 키 = job_postings.hrq_doc
INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_types, target_tiers, target_stage, target_secs, filter_by, method, top_k, phase, status) VALUES
 ('project_vs_project', '{project}',                 '{project}',  '{3}', '1차', NULL,   '{dept,level}', 'hybrid',     3, 'screening', 'confirmed'),
 ('tech_vs_project',    '{tech_experience}',         '{project}',  '{3}', '1차', NULL,   '{dept,level}', 'hybrid',     3, 'screening', 'confirmed'),
 ('career_vs_project',  '{career_duty}',             '{project}',  '{3}', '1차', NULL,   '{dept,level}', 'hybrid',     3, 'screening', 'proposed'),
 ('motivation_vs_hrq',  '{motivation}',              '{criteria}', '{0}', '1차', '{s3}', '{}',           'designated', 1, 'screening', 'confirmed'),
 ('hyde_talent',        '{aspiration,personality}',  '{talent}',   '{0}', '2차', NULL,   '{}',           'hyde',       3, 'post_pass', 'confirmed');

-- ─────────────────────────────────────────────────────────────
-- E. 공고 데이터: 언어 세 경우를 모두 둔다 (결정 6)
-- ─────────────────────────────────────────────────────────────
UPDATE job_postings SET career_level = '주니어', min_relevant_months = 24, max_relevant_months = 59,
       required_langs = '{python}', topic = 'TKT', hrq_doc = 'HRQ-BE-TKT' WHERE posting_code = 'JP-BE-01';
UPDATE job_postings SET required_langs = '{python}', topic = 'TKT', hrq_doc = 'HRQ-BE-TKT'
 WHERE posting_code = 'JP-BE-02';
INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months, max_relevant_months,
                          required_langs, topic, hrq_doc) VALUES
 ('JP-BE-03', 'BE', '예매 서버 개발',     '신입',    0, 23,  '{java}',        'TKT', 'HRQ-BE-TKT'),
 ('JP-BE-04', 'BE', '의료 영상 플랫폼',   '시니어', 60, NULL, '{python,java}', 'MED', 'HRQ-BE-MED');
