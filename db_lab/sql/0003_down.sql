-- 0003 되돌리기: 0001·0002 상태로 (적재된 회사 문서는 사라진다)
DELETE FROM job_postings WHERE posting_code IN ('JP-BE-03','JP-BE-04');

-- 회사 문서가 지워지므로 그 문서를 가리키던 검색 근거도 지운다 (11-06 수정: 근거가 있으면 FK 오류로 실패했음)
DELETE FROM resume_evidence;
ALTER TABLE resume_evidence DROP CONSTRAINT IF EXISTS resume_evidence_query_kind_fkey;
ALTER TABLE resume_evidence DROP CONSTRAINT IF EXISTS resume_evidence_chunk_id_fkey;
DROP VIEW IF EXISTS v_search_chunks;
DROP TABLE retrieval_pairs;
DROP TABLE doc_chunks;
DROP FUNCTION guard_chunk_forbid();
DROP TABLE company_docs;

CREATE TABLE company_docs (
    doc_id          text PRIMARY KEY,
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
    raw_text        text NOT NULL,
    meta            jsonb NOT NULL DEFAULT '{}',
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CHECK ((doc_type = 'incident') = (incident_status IS NOT NULL)),
    CHECK (NOT (doc_type = 'incident' AND incident_status = 'open' AND tier >= 3)),
    CHECK (NOT (doc_type = 'project' AND tier = 3 AND NOT is_public)),
    CHECK (doc_type <> 'hr_request' OR tier = 3),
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
    chunk_text   text NOT NULL,
    embed_text   text NOT NULL,
    embedding    vector(1024),
    embed_model  text,
    meta         jsonb NOT NULL DEFAULT '{}',
    UNIQUE (doc_id, ord),
    CHECK (embedding IS NULL OR embed_model IS NOT NULL)
);
CREATE INDEX doc_chunks_hnsw ON doc_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX doc_chunks_doc ON doc_chunks (doc_id);

CREATE TABLE retrieval_pairs (
    query_kind         text PRIMARY KEY,
    source_fields      text[] NOT NULL,
    target_doc_type    text NOT NULL,
    target_index_type  text CHECK (target_index_type IN ('tech','nontech')),
    target_tiers       smallint[] NOT NULL,
    method             text NOT NULL CHECK (method IN ('hybrid','hyde')),
    fusion_group       text,
    top_k              smallint NOT NULL DEFAULT 3,
    phase              text NOT NULL CHECK (phase IN ('screening','post_pass')),
    status             text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed','proposed'))
);
INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_type, target_index_type, target_tiers, method, fusion_group, top_k, phase, status) VALUES
 ('project_vs_project', '{project}',             'project',    'tech',    '{3}', 'hybrid', NULL, 3, 'screening', 'confirmed'),
 ('tech_vs_incident',   '{tech_experience}',     'incident',   'tech',    '{3}', 'hybrid', NULL, 3, 'screening', 'confirmed'),
 ('tech_vs_hr',         '{tech_experience}',     'hr_request', 'tech',    '{3}', 'hybrid', 'hr', 3, 'screening', 'confirmed'),
 ('motivation_vs_hr',   '{motivation}',          'hr_request', 'nontech', '{3}', 'hybrid', 'hr', 3, 'screening', 'confirmed'),
 ('career_vs_hr',       '{career_duty}',         'hr_request', 'tech',    '{3}', 'hybrid', NULL, 3, 'screening', 'proposed'),
 ('hyde_talent',        '{aspiration,personality}', 'talent', 'nontech', '{4}', 'hyde',   NULL, 3, 'post_pass', 'confirmed');
ALTER TABLE resume_evidence ADD CONSTRAINT resume_evidence_query_kind_fkey FOREIGN KEY (query_kind) REFERENCES retrieval_pairs;
ALTER TABLE resume_evidence ADD CONSTRAINT resume_evidence_chunk_id_fkey FOREIGN KEY (chunk_id) REFERENCES doc_chunks;

DELETE FROM skill_aliases WHERE alias IN ('파이썬','자바');
ALTER TABLE screening_evaluations ADD COLUMN score numeric(5,2);
UPDATE screening_filters SET passed = false WHERE passed IS NULL;
ALTER TABLE screening_filters ALTER COLUMN passed SET NOT NULL;

DROP VIEW v_hard_filter;
DROP VIEW v_relevant_months;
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
DROP FUNCTION career_band(integer);

ALTER TABLE job_postings DROP CONSTRAINT job_postings_career_level_check;
UPDATE job_postings SET career_level = '경력', max_relevant_months = NULL, required_langs = '{python,java}'
 WHERE posting_code = 'JP-BE-01';
UPDATE job_postings SET required_langs = '{python,java}' WHERE posting_code = 'JP-BE-02';
UPDATE job_postings SET career_level = '경력' WHERE career_level = '시니어';
ALTER TABLE job_postings DROP COLUMN topic, DROP COLUMN hrq_doc;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_career_level_check
    CHECK (career_level IN ('신입','주니어','경력'));
