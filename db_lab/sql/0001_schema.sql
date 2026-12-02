-- 정돌테크 면접 시스템 DB — 1차 서류 범위 (DB TRD 11-06 v0.1)
-- 원칙: Postgres 하나에 RDB · pgvector · LangGraph 체크포인터(PostgresSaver.setup()이 따로 만듦)
-- 규칙은 가능한 한 DB 제약으로 강제한다. 앱 코드가 틀려도 잘못된 행이 들어가지 않게.

CREATE EXTENSION IF NOT EXISTS vector;

-- ─────────────────────────────────────────────────────────────
-- A. 기준 데이터
-- ─────────────────────────────────────────────────────────────

-- 직군: 개발 직군만 (11-06 결정). 모든 공고에 Java·Python 필수 규칙이 걸린다.
CREATE TABLE job_families (
    code  text PRIMARY KEY CHECK (code IN ('BE','AI','FE','EMB','DATA')),
    name  text NOT NULL
);

-- 기술 사전 (계정주 제공 6분류)
CREATE TABLE skills (
    skill_id        integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name            text NOT NULL UNIQUE,
    category        text NOT NULL CHECK (category IN
                      ('language','data_messaging','framework','database','devops','design_pm')),
    subcategory     text,
    is_coding_lang  boolean NOT NULL DEFAULT false,     -- 코딩 테스트 언어 (Python·Java만 true)
    CHECK (NOT is_coding_lang OR name IN ('Python','Java'))
);

-- 표기 정규화 (M-7): 소문자 별칭 → 기술
CREATE TABLE skill_aliases (
    alias     text PRIMARY KEY CHECK (alias = lower(alias)),
    skill_id  integer NOT NULL REFERENCES skills
);

-- 보유기술 분야 매핑 (11-06 결정: 양식 원문은 그대로, 표준 분야로 매핑)
CREATE TABLE skill_field_map (
    field_raw  text PRIMARY KEY,
    field_std  text NOT NULL CHECK (field_std IN
                 ('백엔드 개발','프론트엔드 개발','데이터베이스','설계 및 구현','트래픽 처리',
                  '예외 처리','테스트','개발환경','API 활용','협업','기타'))
);

-- 프롬프트에 통째로 넣는 문서 (회사·서비스 개요 등). 검색하지 않음.
CREATE TABLE prompt_contexts (
    key         text NOT NULL,
    version     integer NOT NULL,
    body        text NOT NULL,
    is_active   boolean NOT NULL DEFAULT true,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (key, version)
);
CREATE UNIQUE INDEX prompt_contexts_one_active ON prompt_contexts (key) WHERE is_active;

-- ─────────────────────────────────────────────────────────────
-- B. 공고 (RDB 조회)
-- ─────────────────────────────────────────────────────────────

CREATE TABLE job_postings (
    posting_code         text PRIMARY KEY,                       -- JP-BE-01
    job_family           text NOT NULL REFERENCES job_families,
    title                text NOT NULL,
    career_level         text NOT NULL CHECK (career_level IN ('신입','주니어','경력')),
    min_relevant_months  integer NOT NULL DEFAULT 0 CHECK (min_relevant_months >= 0),
    max_relevant_months  integer CHECK (max_relevant_months IS NULL OR max_relevant_months >= min_relevant_months),
    -- 공고에 Python·Java 중 하나 이상 필수 (11-06 계정주 규칙)
    required_langs       text[] NOT NULL
                         CHECK (cardinality(required_langs) >= 1
                                AND required_langs <@ ARRAY['python','java']::text[]),
    status               text NOT NULL DEFAULT 'open' CHECK (status IN ('draft','open','closed')),
    opens_at             date,
    closes_at            date,
    CHECK (closes_at IS NULL OR opens_at IS NULL OR closes_at >= opens_at)
);

-- 필수·우대 기술. 점수 반영 여부는 미결(언어 외 우대 기술은 점수 없음?) → 컬럼만 둠
CREATE TABLE posting_skills (
    posting_code  text NOT NULL REFERENCES job_postings ON DELETE CASCADE,
    skill_id      integer NOT NULL REFERENCES skills,
    kind          text NOT NULL CHECK (kind IN ('required','preferred')),
    PRIMARY KEY (posting_code, skill_id)
);

-- 직무 기술서: 공고당 하나, 키 조회 후 프롬프트에 통째로 (11-06 결정 1, 유사도 검색 안 함)
CREATE TABLE job_descriptions (
    posting_code  text NOT NULL REFERENCES job_postings ON DELETE CASCADE,
    version       integer NOT NULL,
    body          text NOT NULL,
    is_active     boolean NOT NULL DEFAULT true,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (posting_code, version)
);
CREATE UNIQUE INDEX job_descriptions_one_active ON job_descriptions (posting_code) WHERE is_active;

-- ─────────────────────────────────────────────────────────────
-- C. 지원자 · 지원 · 이력서
-- ─────────────────────────────────────────────────────────────

CREATE TABLE candidates (
    candidate_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    candidate_code  text NOT NULL UNIQUE,          -- 가상 지원자 B01, B07 …
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- 개인정보는 분리. LLM 프롬프트·임베딩·LangSmith에 넣지 않는다 (blind).
CREATE TABLE candidate_pii (
    candidate_id  bigint PRIMARY KEY REFERENCES candidates ON DELETE CASCADE,
    name          text NOT NULL,
    gender        text,
    birth_date    date,
    phone         text,
    email         text,
    address       text,
    github_url    text,
    purge_after   date            -- 파기 예정일 (기한 규칙 미결)
);

-- 한 사람이 여러 공고에 지원 가능 (M-4)
CREATE TABLE applications (
    application_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    candidate_id      bigint NOT NULL REFERENCES candidates ON DELETE CASCADE,
    posting_code      text NOT NULL REFERENCES job_postings,
    status            text NOT NULL DEFAULT 'submitted' CHECK (status IN
                        ('submitted','screen_failed','screen_passed','coding','interview',
                         'final_pass','final_fail','withdrawn')),
    as_of             date NOT NULL,           -- 연차 계산 기준일 (M-2)
    submitted_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (candidate_id, posting_code)
);

CREATE TABLE resumes (
    resume_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id  bigint NOT NULL UNIQUE REFERENCES applications ON DELETE CASCADE,
    form_version    text NOT NULL,             -- 'v0.3'
    file_name       text,
    file_sha256     text,
    headline        text,                      -- 이력서 첫 칸 3줄
    extracted       jsonb NOT NULL,            -- 정제 JSON 원본 (재적재 기준)
    loaded_at       timestamptz NOT NULL DEFAULT now()
);

-- 연월은 그 달 1일로 저장
CREATE TABLE resume_educations (
    resume_id   bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    ord         smallint NOT NULL,
    start_ym    date, end_ym date,
    school      text NOT NULL,                 -- blind: LLM에 넣지 않음
    major       text,
    gpa         numeric(3,2), gpa_scale numeric(3,1),
    status      text,
    PRIMARY KEY (resume_id, ord),
    CHECK (gpa IS NULL OR (gpa_scale IS NOT NULL AND gpa <= gpa_scale))
);

CREATE TABLE resume_awards (
    resume_id   bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    ord         smallint NOT NULL,
    award_ym    date, name text NOT NULL, issuer text, description text,
    PRIMARY KEY (resume_id, ord)
);

CREATE TABLE resume_careers (
    resume_id    bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    ord          smallint NOT NULL,
    company      text NOT NULL,
    role         text,
    start_ym     date NOT NULL,
    end_ym       date,                         -- null = 재직 중
    months       integer NOT NULL CHECK (months >= 0),
    summary_line text,                         -- 경력사항 칸 한 줄
    duty_detail  text,                         -- 경력직무 상세 '수행 직무' (M-3: 200자 규칙 제외)
    is_relevant  boolean,                      -- null = 미판정. 연차 판정에는 true만 셈
    PRIMARY KEY (resume_id, ord),
    CHECK (end_ym IS NULL OR end_ym >= start_ym)
);

CREATE TABLE resume_certs (
    resume_id    bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    ord          smallint NOT NULL,
    acquired_ym  date, name text NOT NULL, issuer text,
    PRIMARY KEY (resume_id, ord)
);

CREATE TABLE resume_trainings (
    resume_id    bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    ord          smallint NOT NULL,
    start_ym     date, end_ym date, institution text, course text NOT NULL, detail text,
    PRIMARY KEY (resume_id, ord)
);

-- 보유기술 한 행 = 양식의 한 행. '기재사항 없음'은 is_empty
CREATE TABLE resume_skills (
    resume_skill_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    resume_id        bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    ord              smallint NOT NULL,
    field_raw        text NOT NULL,
    skill_text_raw   text NOT NULL,            -- '기술내역' 칸 원문
    description      text,                     -- '설명' 칸 (언어 판정에 쓰지 않음: 부정문 오탐)
    is_empty         boolean NOT NULL DEFAULT false,
    UNIQUE (resume_id, ord)
);

-- 기술내역을 쉼표·슬래시로 나눈 토큰. 사전에 없으면 skill_id null
CREATE TABLE resume_skill_items (
    resume_skill_id  bigint NOT NULL REFERENCES resume_skills ON DELETE CASCADE,
    token_raw        text NOT NULL,
    skill_id         integer REFERENCES skills,
    PRIMARY KEY (resume_skill_id, token_raw)
);

CREATE TABLE resume_projects (
    resume_id       bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    ord             smallint NOT NULL,
    title           text NOT NULL,
    url             text,
    start_date      date, end_date date,
    team_size       smallint CHECK (team_size IS NULL OR team_size >= 1),
    motivation      text, env_raw text, role text, process_result text, reflection text,
    PRIMARY KEY (resume_id, ord)
);

CREATE TABLE resume_essays (
    resume_id  bigint NOT NULL REFERENCES resumes ON DELETE CASCADE,
    item       text NOT NULL CHECK (item IN ('지원동기','기술수행경험','입사후포부','성격장단점')),
    body       text NOT NULL,
    PRIMARY KEY (resume_id, item)
);

-- ─────────────────────────────────────────────────────────────
-- D. 이력서 벡터 (청킹하지 않음: 항목 하나 = 벡터 하나)
--    100자 이상 항목만 요약 → 요약을 임베딩 (11-06 결정 3). 100자 미만은 RDB에만.
-- ─────────────────────────────────────────────────────────────

CREATE TABLE resume_text_units (
    unit_id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id      bigint NOT NULL REFERENCES applications ON DELETE CASCADE,
    source_field        text NOT NULL CHECK (source_field IN
                          ('career_duty','project','motivation','tech_experience','aspiration','personality')),
    source_ord          smallint NOT NULL DEFAULT 1,     -- 경력·프로젝트가 여러 개일 때
    phase               text NOT NULL CHECK (phase IN ('screening','post_pass')),
    original            text NOT NULL,
    char_len            integer GENERATED ALWAYS AS (char_length(original)) STORED,
    summary             text,
    summary_model       text,
    summary_prompt_ver  text,
    embedding           vector(1024),                     -- bge-m3
    embed_model         text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (application_id, source_field, source_ord),
    -- 입사후포부·성격은 합격 후 단계에서만
    CHECK ((source_field IN ('aspiration','personality')) = (phase = 'post_pass')),
    -- 100자 규칙: 임베딩은 100자 이상이고 요약이 있을 때만
    CHECK (embedding IS NULL OR (char_len >= 100 AND summary IS NOT NULL AND embed_model IS NOT NULL)),
    CHECK (summary IS NULL OR (char_len >= 100 AND summary_model IS NOT NULL AND summary_prompt_ver IS NOT NULL))
);
CREATE INDEX resume_text_units_hnsw ON resume_text_units USING hnsw (embedding vector_cosine_ops);

-- ─────────────────────────────────────────────────────────────
-- E. 회사 문서 (원문 / 청크)
-- ─────────────────────────────────────────────────────────────

CREATE TABLE company_docs (
    doc_id          text PRIMARY KEY,                 -- META_SPEC v0.3 문서 ID
    company         text NOT NULL DEFAULT '정돌테크',
    doc_type        text NOT NULL CHECK (doc_type IN
                      ('project','incident','hr_request','talent','criteria','unit_code','research','issue')),
    title           text NOT NULL,
    tier            smallint NOT NULL CHECK (tier BETWEEN 1 AND 4),
    is_public       boolean NOT NULL DEFAULT false,
    incident_status text CHECK (incident_status IN ('resolved','open')),
    job_families    text[] NOT NULL DEFAULT '{}',
    version         integer NOT NULL DEFAULT 1,
    is_active       boolean NOT NULL DEFAULT true,
    raw_text        text NOT NULL,                    -- 재청킹·재임베딩 기준
    meta            jsonb NOT NULL DEFAULT '{}',
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CHECK ((doc_type = 'incident') = (incident_status IS NOT NULL)),
    -- 미해결 장애는 tier 3 이상 불가 (기밀)
    CHECK (NOT (doc_type = 'incident' AND incident_status = 'open' AND tier >= 3)),
    -- 진행 중 프로젝트가 tier 3이려면 공개 문서여야 함
    CHECK (NOT (doc_type = 'project' AND tier = 3 AND NOT is_public)),
    -- 인사과 요구사항은 tier 3 (11-06 결정 6)
    CHECK (doc_type <> 'hr_request' OR tier = 3),
    -- 공용 기준 문서는 tier 4
    CHECK (doc_type NOT IN ('talent','criteria','unit_code') OR tier = 4)
);

CREATE TABLE doc_chunks (
    chunk_id     text PRIMARY KEY,
    doc_id       text NOT NULL REFERENCES company_docs ON DELETE CASCADE,
    ord          smallint NOT NULL,
    section      text,
    index_type   text NOT NULL CHECK (index_type IN ('tech','nontech')),
    dept         text,
    difficulty   text,
    chunk_text   text NOT NULL,                       -- LLM에 넣는 본문 (BM25도 이것으로)
    embed_text   text NOT NULL,                       -- 머리말 포함 임베딩 텍스트
    embedding    vector(1024),
    embed_model  text,
    meta         jsonb NOT NULL DEFAULT '{}',
    UNIQUE (doc_id, ord),
    CHECK (embedding IS NULL OR embed_model IS NOT NULL)
);
CREATE INDEX doc_chunks_hnsw ON doc_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX doc_chunks_doc ON doc_chunks (doc_id);

-- ─────────────────────────────────────────────────────────────
-- F. 검색 짝 정의와 1차 결과
-- ─────────────────────────────────────────────────────────────

-- 이력서 항목 → 회사 문서 검색 짝 (계정주 설계 38~44줄 + 11-06 결정)
CREATE TABLE retrieval_pairs (
    query_kind         text PRIMARY KEY,
    source_fields      text[] NOT NULL,
    target_doc_type    text NOT NULL,
    target_index_type  text CHECK (target_index_type IN ('tech','nontech')),
    target_tiers       smallint[] NOT NULL,
    method             text NOT NULL CHECK (method IN ('hybrid','hyde')),
    fusion_group       text,                 -- 같은 그룹은 RRF로 합침
    top_k              smallint NOT NULL DEFAULT 3,
    phase              text NOT NULL CHECK (phase IN ('screening','post_pass')),
    status             text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed','proposed'))
);

-- 하드 필터 결과 (언어·연차). 하나라도 false면 screen_failed
CREATE TABLE screening_filters (
    application_id  bigint NOT NULL REFERENCES applications ON DELETE CASCADE,
    rule            text NOT NULL CHECK (rule IN ('coding_lang','career_months')),
    passed          boolean NOT NULL,
    detail          jsonb NOT NULL,
    checked_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (application_id, rule)
);

-- 검색 근거. 점수가 아니다. 근거가 없으면 chunk_id·rank 모두 null 한 행 ("근거 없음")
CREATE TABLE resume_evidence (
    evidence_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id  bigint NOT NULL REFERENCES applications ON DELETE CASCADE,
    query_kind      text NOT NULL REFERENCES retrieval_pairs,
    unit_ids        bigint[] NOT NULL,
    hyde_text       text,
    chunk_id        text REFERENCES doc_chunks,
    rank            smallint,
    rrf_score       real,
    bm25_rank       smallint,
    vec_rank        smallint,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK ((chunk_id IS NULL) = (rank IS NULL))
);
CREATE INDEX resume_evidence_app ON resume_evidence (application_id, query_kind);

CREATE TABLE rubrics (
    rubric_id  text NOT NULL,
    version    integer NOT NULL,
    stage      text NOT NULL CHECK (stage IN ('screening','coding','interview','final')),
    body       jsonb NOT NULL,
    PRIMARY KEY (rubric_id, version)
);

-- 1차 LLM 평가. 1차에서 LLM이 점수를 내는가는 종합 TRD 상충 #1 미결 → score nullable
CREATE TABLE screening_evaluations (
    evaluation_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id  bigint NOT NULL REFERENCES applications ON DELETE CASCADE,
    rubric_id       text NOT NULL,
    rubric_version  integer NOT NULL,
    score           numeric(5,2),
    rationale       text,
    evidence_ids    bigint[] NOT NULL DEFAULT '{}',
    llm_model       text NOT NULL,
    prompt_version  text NOT NULL,
    verify_status   text NOT NULL DEFAULT 'pending' CHECK (verify_status IN ('pending','passed','failed')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (rubric_id, rubric_version) REFERENCES rubrics
);

-- ─────────────────────────────────────────────────────────────
-- G. 1단계 하드 필터 뷰 (SQL 한 곳에서 판정)
-- ─────────────────────────────────────────────────────────────

-- 지원자 코딩 언어: '기술내역' 토큰에서만
CREATE VIEW v_applicant_coding_langs AS
SELECT a.application_id,
       COALESCE(array_agg(DISTINCT lower(s.name)) FILTER (WHERE s.is_coding_lang), '{}') AS langs
FROM applications a
JOIN resumes r            ON r.application_id = a.application_id
LEFT JOIN resume_skills rs      ON rs.resume_id = r.resume_id AND NOT rs.is_empty
LEFT JOIN resume_skill_items ri ON ri.resume_skill_id = rs.resume_skill_id
LEFT JOIN skills s              ON s.skill_id = ri.skill_id
GROUP BY a.application_id;

CREATE VIEW v_relevant_months AS
SELECT a.application_id,
       COALESCE(sum(c.months) FILTER (WHERE c.is_relevant), 0)::int      AS relevant_months,
       COALESCE(sum(c.months), 0)::int                                     AS total_months,
       count(*) FILTER (WHERE c.ord IS NOT NULL AND c.is_relevant IS NULL) AS unjudged_careers
FROM applications a
JOIN resumes r ON r.application_id = a.application_id
LEFT JOIN resume_careers c ON c.resume_id = r.resume_id
GROUP BY a.application_id;

CREATE VIEW v_hard_filter AS
SELECT a.application_id, a.posting_code, p.required_langs, l.langs,
       (l.langs && p.required_langs)                                        AS lang_ok,
       m.relevant_months, m.total_months, m.unjudged_careers,
       (m.relevant_months >= p.min_relevant_months
        AND (p.max_relevant_months IS NULL OR m.relevant_months <= p.max_relevant_months)) AS months_ok
FROM applications a
JOIN job_postings p            ON p.posting_code = a.posting_code
JOIN v_applicant_coding_langs l ON l.application_id = a.application_id
JOIN v_relevant_months m        ON m.application_id = a.application_id;

-- 입사후포부·성격 벡터는 1차 합격자만 (계정주 설계 18~20줄)
CREATE FUNCTION guard_post_pass_unit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.phase = 'post_pass' AND NOT EXISTS (
       SELECT 1 FROM applications
       WHERE application_id = NEW.application_id
         AND status IN ('screen_passed','coding','interview','final_pass','final_fail')) THEN
    RAISE EXCEPTION 'POST_PASS_BEFORE_PASS: application % 은 1차 합격 전입니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER resume_text_units_post_pass
  BEFORE INSERT OR UPDATE ON resume_text_units
  FOR EACH ROW EXECUTE FUNCTION guard_post_pass_unit();
