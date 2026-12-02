-- 0006 1차 평가 (이력서 세션 초안, DB 세션 합침 11-06 18시 30분, 5절 a~e 모두 ①) — DB 세션 0005_incident_tier3 위에 얹는다
-- 장애 회고(INC) tier 3과 tech_vs_project ⊇ incident는 DB 0005에 있으므로 여기서 다루지 않는다.
-- 이력서 세션 계정주 결정 (11-06):
--   A. 기술수행 요약 ↔ 인력 요청서 s2 '핵심 경험 요건' (지정 검색)                    → tech_vs_hrq_req   [계정주 ①]
--   B. 지원동기 짝에 기술수행 요약을 함께 넣는다 (HRQ s3, 지정 검색)                    → motivation_vs_hrq [계정주 ①]
--   C. 유사도로 들어갈 만한 부서를 참고로 보여 준다 (공고 직무로 거르지 않는 검색)      → dept_scan
--   D. 보유기술 표 전체를 이력서 단위 하나로 요약·임베딩                              → source_field 'skills'
--   E. 1차 결과 = 요건별 라벨 + 인용 + 의견. 점수·합불·배치 문구 없음                  → screening_labels
--   F. LLM은 평가 전에 항목별 유사도를 보고 의견을 쓰고, 점수와 의견을 지원자·항목별로 RDB에
--      → resume_similarity, screening_similarity_opinions, screening_dept_matches

-- D. 보유기술 단위 ─────────────────────────────────────────
ALTER TABLE resume_text_units DROP CONSTRAINT resume_text_units_source_field_check;
ALTER TABLE resume_text_units ADD CONSTRAINT resume_text_units_source_field_check CHECK (source_field IN
  ('career_duty','project','skills','motivation','tech_experience','aspiration','personality'));

-- A·B·C. 검색 짝 ───────────────────────────────────────────
INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_types, target_tiers, target_stage, target_secs, filter_by, method, top_k, phase, status) VALUES
 ('tech_vs_hrq_req', '{tech_experience}', '{criteria}', '{0}', '1차', '{s2}', '{}',      'designated', 1,  'screening', 'confirmed'),
 ('dept_scan',       '{project,tech_experience,career_duty,skills}', '{project,incident}', '{3}', '1차', NULL, '{level}',
                     'hybrid', 10, 'screening', 'confirmed');
UPDATE retrieval_pairs SET source_fields = '{motivation,tech_experience}' WHERE query_kind = 'motivation_vs_hrq';
UPDATE retrieval_pairs SET source_fields = '{career_duty,skills}'         WHERE query_kind = 'career_vs_project';

-- 검색 근거에 참고 점수·대체 경로 표시 (점수 아님: rerank_score는 '근거 매칭 강도(참고)')
ALTER TABLE resume_evidence
  ADD COLUMN rerank_score real,                         -- bge-reranker, 0~1, 확률 아님. 재정렬 안 하면 NULL
  ADD COLUMN notes text[] NOT NULL DEFAULT '{}';        -- bm25_empty, dense_standin, rerank_skipped, no_candidates, designated …

-- E. 요건별 라벨 ───────────────────────────────────────────
INSERT INTO rubrics (rubric_id, version, stage, body) VALUES
 ('SCR-HRQ', 1, 'screening',
  '{"requirements_from": "부서 인력 요청서 s2 (핵심 경험 요건·경험 요건·우대 기술)",
    "labels": ["충족","부분","부족","근거 없음"], "no_score": true, "no_verdict": true,
    "awards_certs": "서류 전형 가이드 s4·s5, 인력 요청서 s4 (의견만)"}');

ALTER TABLE screening_evaluations
  ADD COLUMN opinion      jsonb NOT NULL DEFAULT '{}',  -- 수상·자격 의견, 2차 확인할 점, 요건 출처 청크
  ADD COLUMN issues       text[] NOT NULL DEFAULT '{}', -- 출력 검증 기록 (RETRY:…, QUOTE_NEGATED:… 등)
  ADD COLUMN dept_opinion text;                         -- 부서별 근거 연결에 대한 LLM 의견 (참고, 배치 판정 아님)

CREATE TABLE screening_labels (
    evaluation_id    bigint NOT NULL REFERENCES screening_evaluations ON DELETE CASCADE,
    requirement_id   text NOT NULL,                     -- HRQ-BE-TKT-R1 … (s2 문장 순서)
    kind             text NOT NULL CHECK (kind IN ('core','experience','preferred')),
    requirement      text NOT NULL,                     -- 요청서 원문 문장
    label            text NOT NULL CHECK (label IN ('충족','부분','부족','근거 없음')),
    candidate_quote  text,                              -- 이력서 원문 그대로
    source_field     text,
    chunk_id         text REFERENCES doc_chunks,
    reason           text NOT NULL,
    PRIMARY KEY (evaluation_id, requirement_id),
    CHECK (label NOT IN ('충족','부분') OR candidate_quote IS NOT NULL),
    CHECK (label <> '근거 없음' OR candidate_quote IS NULL)
);

-- F. 항목별 유사도 · LLM 의견 · 부서별 근거 ───────────────────
-- resume_similarity는 '근거'가 아니라 resume_evidence의 근거를 이력서 항목별로 쪼갠 내역이다
-- (근거의 기준 저장 위치는 그대로 resume_evidence). 그래도 1차에 tier 1·2가 못 들어오게 같은 범위 트리거를 건다.
CREATE TABLE resume_similarity (
    application_id  bigint NOT NULL REFERENCES applications ON DELETE CASCADE,
    query_kind      text NOT NULL REFERENCES retrieval_pairs,
    unit_id         bigint NOT NULL REFERENCES resume_text_units ON DELETE CASCADE,
    source_field    text NOT NULL,
    source_ord      smallint NOT NULL,
    chunk_id        text NOT NULL REFERENCES doc_chunks,
    bm25_rank       smallint,                           -- 이 항목으로 검색한 순위 (후보 20개 밖이면 NULL)
    vec_rank        smallint,
    dense_mode      text NOT NULL CHECK (dense_mode IN ('pgvector','standin')),
    rerank_score    real,                               -- 근거 매칭 강도(참고)
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (application_id, query_kind, unit_id, chunk_id)
);
CREATE INDEX resume_similarity_app ON resume_similarity (application_id);
CREATE TRIGGER resume_similarity_scope BEFORE INSERT OR UPDATE ON resume_similarity
  FOR EACH ROW EXECUTE FUNCTION guard_evidence_scope();          -- 0004 함수 재사용 (query_kind·chunk_id 열 이름 같음)

CREATE TABLE screening_similarity_opinions (
    evaluation_id   bigint NOT NULL REFERENCES screening_evaluations ON DELETE CASCADE,
    application_id  bigint NOT NULL REFERENCES applications ON DELETE CASCADE,
    chunk_id        text NOT NULL REFERENCES doc_chunks,
    item            text NOT NULL,                      -- 'project#1' = resume_similarity.source_field || '#' || source_ord
    opinion         text NOT NULL,
    PRIMARY KEY (evaluation_id, chunk_id, item)
);

CREATE TABLE screening_dept_matches (
    evaluation_id   bigint NOT NULL REFERENCES screening_evaluations ON DELETE CASCADE,
    application_id  bigint NOT NULL REFERENCES applications ON DELETE CASCADE,
    dept            text NOT NULL CHECK (dept IN ('AI','BE','FE','EMB','DATA')),   -- 청크 dept[] 기준
    hits            smallint NOT NULL,                  -- dept_scan 상위 10개 중 이 부서 청크 수
    best_rank       smallint NOT NULL,
    best_rerank     real,
    docs            text[] NOT NULL,
    PRIMARY KEY (evaluation_id, dept)
);
