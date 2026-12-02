-- 0027 LLM 순위 에이전트(rank_agent) 저장 + 이력서 근거 행 맞춤 (11-11)
-- 종합 평가 세션 「LLM 순위 에이전트 rank_agent」 D21~D23 요청 1~5, 「13:4x 세션 전달」 [이력서 + DB]
--   D21 순위는 LLM(둘씩 비교, 이진 삽입) · D22 LLM 대상 = recommend만, 그 밖은 점수 순으로 그 아래
--   D23 (A,B)·(B,A) 두 번, 엇갈리면 동급 → 점수 순 · 공고 평가 완료 때 상위 6명 확정 패스 뒤 hr_decide
--   D19 예비 합격자 = LLM 순위 상위 5. [대체됨: 0026 v_final_ranking 점수 순 순위 → score_rank 칸]

-- ─── 1. 이력서 근거: judge가 읽는 행을 가리킴 ─────────────────────
-- [대체됨: 0025 src resume = resume_text_units.unit_id]
-- resume_skill = resume_skills.resume_skill_id, resume_essay = resume_essays.item ('기술수행경험'만)
ALTER TABLE final_report_ref DROP CONSTRAINT final_report_ref_src_check;
ALTER TABLE final_report_ref ADD CONSTRAINT final_report_ref_src_check
  CHECK (src IN ('turn','coding','screening','resume_skill','resume_essay'));

CREATE OR REPLACE FUNCTION guard_final_report_ref() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE app bigint; isess bigint; ok boolean;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'REPORT_IMMUTABLE: 보고서 근거는 고치거나 지우지 않습니다';
  END IF;
  SELECT application_id, interview_session_id INTO app, isess FROM final_report WHERE report_id = NEW.report_id;
  ok := CASE NEW.src
    WHEN 'turn' THEN NEW.ref_id ~ '^[0-9]+$' AND EXISTS (
         SELECT 1 FROM interview_turn WHERE session_id = isess AND item = NEW.ref_id::int)
    WHEN 'coding' THEN NEW.ref_id IN ('1','2','3') AND EXISTS (
         SELECT 1 FROM coding_attempt t JOIN coding_session s USING (session_id)
          WHERE s.application_id = app AND t.slot = NEW.ref_id::smallint)
    WHEN 'screening' THEN EXISTS (
         SELECT 1 FROM screening_labels l JOIN screening_evaluations e USING (evaluation_id)
          WHERE e.application_id = app AND l.requirement_id = NEW.ref_id)
    WHEN 'resume_skill' THEN NEW.ref_id ~ '^[0-9]+$' AND EXISTS (
         SELECT 1 FROM resume_skills s JOIN resumes r USING (resume_id)
          WHERE r.application_id = app AND s.resume_skill_id = NEW.ref_id::bigint)
    WHEN 'resume_essay' THEN NEW.ref_id = '기술수행경험' AND EXISTS (
         SELECT 1 FROM resume_essays e JOIN resumes r USING (resume_id)
          WHERE r.application_id = app AND e.item = NEW.ref_id)
  END;
  IF NOT coalesce(ok, false) THEN
    RAISE EXCEPTION 'REPORT_REF_SCOPE: % % 은 application % 의 기록이 아닙니다', NEW.src, NEW.ref_id, app;
  END IF;
  RETURN NEW;
END $$;

-- ─── 2. 둘씩 비교 기록 (쌓기만) ────────────────────────────────
-- winner는 묻는 순서와 상관없이 app_a·app_b 기준 (asked_order = 프롬프트에 먼저 보인 쪽)
CREATE TABLE rank_comparison (
  comparison_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  posting_code  text NOT NULL REFERENCES job_postings,
  app_a         bigint NOT NULL REFERENCES applications(application_id),
  app_b         bigint NOT NULL REFERENCES applications(application_id),
  asked_order   text NOT NULL CHECK (asked_order IN ('ab','ba')),
  phase         text NOT NULL CHECK (phase IN ('insert','finalize')),   -- 이진 삽입 / 확정 패스
  winner        text CHECK (winner IN ('a','b','tie')),                 -- NULL = LLM 실패·검사 실패 (점수 순으로 처리)
  reason        text,
  refs          jsonb NOT NULL DEFAULT '[]',     -- 두 보고서 칸 가리킴 (검사는 코드)
  provider      text NOT NULL CHECK (provider IN ('anthropic','openai','ollama')),
  model         text NOT NULL, prompt_version text,
  attempt       smallint NOT NULL DEFAULT 1 CHECK (attempt BETWEEN 1 AND 2),   -- 재요청 1회
  fail_reason   text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (app_a <> app_b),
  CHECK (winner IS NOT NULL OR fail_reason IS NOT NULL)
);
CREATE INDEX rank_comparison_pair ON rank_comparison (posting_code, least(app_a, app_b), greatest(app_a, app_b));

-- ─── 3. 순위 판 (갱신마다 새 판, 옛 판은 고치지 않음) ───────────────
CREATE TABLE llm_ranking_run (
  posting_code  text NOT NULL REFERENCES job_postings,
  version       integer NOT NULL CHECK (version >= 1),
  phase         text NOT NULL CHECK (phase IN ('insert','finalize')),
  application_id bigint REFERENCES applications(application_id),   -- insert: 이번에 넣은 지원 건
  comparisons   smallint NOT NULL DEFAULT 0 CHECK (comparisons >= 0),
  model         text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (posting_code, version),
  CHECK ((phase = 'insert') = (application_id IS NOT NULL))
);

CREATE TABLE llm_ranking (
  posting_code   text NOT NULL,
  version        integer NOT NULL,
  application_id bigint NOT NULL REFERENCES applications(application_id),
  position       smallint NOT NULL CHECK (position >= 1),
  source         text NOT NULL CHECK (source IN ('llm','score_fallback')),   -- score_fallback = '순위 비교 없음'
  PRIMARY KEY (posting_code, version, application_id),
  UNIQUE (posting_code, version, position),
  FOREIGN KEY (posting_code, version) REFERENCES llm_ranking_run
);

-- 최신 판
CREATE VIEW v_llm_ranking_latest AS
SELECT l.*, r.phase, r.created_at
FROM llm_ranking l
JOIN llm_ranking_run r USING (posting_code, version)
WHERE r.version = (SELECT max(version) FROM llm_ranking_run x WHERE x.posting_code = r.posting_code);

-- 순위 확정: recommend가 없거나, 최신 판이 확정 패스이고 그 공고 recommend 전원을 담음
CREATE FUNCTION posting_rank_final(p_posting text) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT NOT EXISTS (
           SELECT 1 FROM final_report f JOIN applications a USING (application_id)
           WHERE a.posting_code = p_posting AND f.conclusion = 'recommend'
             AND NOT EXISTS (SELECT 1 FROM v_llm_ranking_latest l
                             WHERE l.posting_code = p_posting AND l.application_id = f.application_id))
     AND (NOT EXISTS (SELECT 1 FROM final_report f JOIN applications a USING (application_id)
                      WHERE a.posting_code = p_posting AND f.conclusion = 'recommend')
          OR (SELECT phase FROM llm_ranking_run WHERE posting_code = p_posting ORDER BY version DESC LIMIT 1) = 'finalize')
$$;

-- ─── 4. 평가 목록 뷰 바꿈 ───────────────────────────────────
-- 위: recommend (LLM 최신 판 position 순) → 아직 판에 없는 recommend(순위 대기, 점수 순) → 그 밖(점수 순)
DROP VIEW v_final_ranking;
CREATE VIEW v_final_ranking AS
WITH base AS (
  SELECT p.hrq_doc, h.title AS dept_title, p.job_family, f.name AS job_family_name, p.topic,
         a.posting_code, p.title AS posting_title, p.headcount,
         r.application_id, a.candidate_id, a.status, r.report_id, r.conclusion, r.created_at AS report_at,
         cr.q3_scaled AS coding_q3_score, ir.tech_score,
         coalesce(cr.q3_scaled >= pol.gate_coding AND ir.tech_score >= pol.gate_tech, false) AS gate_pass,
         l.position AS llm_position, l.source AS llm_source, l.version AS llm_version,
         pol.preliminary_top
  FROM final_report r
  JOIN applications a USING (application_id)
  JOIN job_postings p USING (posting_code)
  JOIN job_families f ON f.code = p.job_family
  LEFT JOIN company_docs h ON h.doc_id = p.hrq_doc
  LEFT JOIN interview_result ir ON ir.session_id = r.interview_session_id
  LEFT JOIN coding_session cs ON cs.application_id = r.application_id
  LEFT JOIN coding_result cr ON cr.session_id = cs.session_id
  LEFT JOIN v_llm_ranking_latest l ON l.posting_code = a.posting_code AND l.application_id = r.application_id
                                  AND r.conclusion = 'recommend'
  CROSS JOIN hiring_policy pol
), ranked AS (
  SELECT b.*,
         row_number() OVER (PARTITION BY posting_code
                            ORDER BY coding_q3_score DESC NULLS LAST, tech_score DESC NULLS LAST, report_at, application_id) AS score_rank,
         CASE WHEN conclusion = 'recommend' AND llm_position IS NOT NULL THEN 0
              WHEN conclusion = 'recommend' THEN 1 ELSE 2 END AS grp
  FROM base b
)
SELECT hrq_doc, dept_title, job_family, job_family_name, topic, posting_code, posting_title, headcount,
       application_id, candidate_id, status, report_id, conclusion,
       CASE conclusion WHEN 'recommend' THEN '추천' WHEN 'extra_interview' THEN '추가 면접'
                       WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       coding_q3_score, tech_score, gate_pass,
       row_number() OVER (PARTITION BY posting_code ORDER BY grp, llm_position, score_rank)::smallint AS rank_in_posting,
       CASE grp WHEN 0 THEN llm_source WHEN 1 THEN 'pending' ELSE 'score' END AS rank_source,   -- pending = '순위 대기'
       llm_version, score_rank::smallint AS score_rank,                                         -- score_rank = 상세 비교용
       (grp = 0 AND llm_position <= preliminary_top) AS preliminary,                            -- 표시 라벨, 상태 아님
       report_at
FROM ranked;
COMMENT ON VIEW v_final_ranking IS '평가 목록: recommend = LLM 순위(D21·D22), 그 밖 = 점수 순으로 아래. preliminary = LLM 상위 n(D19). score_rank = 점수 순(참고). gate_pass = D17. 합산 없음';

DROP VIEW v_posting_eval_status;
CREATE VIEW v_posting_eval_status AS
SELECT p.posting_code, p.title, p.hrq_doc, p.headcount,
       count(*) FILTER (WHERE a.status IN ('invite_sent','coding','interview')) AS in_progress,
       count(*) FILTER (WHERE a.status = 'report_ready')                    AS report_ready,
       count(*) FILTER (WHERE a.status IN ('final_pass','final_fail'))      AS decided,
       count(*) FILTER (WHERE a.status = 'no_show')                         AS no_show,
       posting_eval_complete(p.posting_code)                                AS complete,
       posting_rank_final(p.posting_code)                                   AS rank_final,
       (SELECT max(created_at) FROM llm_ranking_run r WHERE r.posting_code = p.posting_code AND r.phase = 'finalize') AS rank_finalized_at
FROM job_postings p LEFT JOIN applications a USING (posting_code)
GROUP BY p.posting_code, p.title, p.hrq_doc, p.headcount;

-- ═══ 검사 ═══════════════════════════════════════════════════

-- 비교·순위: 같은 공고, 둘 다 recommend 보고서. 넣은 뒤 고치지 않음
CREATE FUNCTION rank_member_ok(p_posting text, p_app bigint) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM final_report f JOIN applications a USING (application_id)
                 WHERE f.application_id = p_app AND a.posting_code = p_posting AND f.conclusion = 'recommend')
$$;

CREATE FUNCTION guard_rank_comparison() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'RANK_APPEND_ONLY: 순위 비교·순위 판은 고치거나 지우지 않습니다 (새 판을 쌓으세요)';
  END IF;
  IF NOT rank_member_ok(NEW.posting_code, NEW.app_a) OR NOT rank_member_ok(NEW.posting_code, NEW.app_b) THEN
    RAISE EXCEPTION 'RANK_NOT_RECOMMEND: application %·% 이 공고 % 의 recommend 보고서가 아닙니다', NEW.app_a, NEW.app_b, NEW.posting_code;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER rank_comparison_guard BEFORE INSERT OR UPDATE OR DELETE ON rank_comparison
  FOR EACH ROW EXECUTE FUNCTION guard_rank_comparison();

CREATE FUNCTION guard_llm_ranking() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'RANK_APPEND_ONLY: 순위 비교·순위 판은 고치거나 지우지 않습니다 (새 판을 쌓으세요)';
  END IF;
  IF TG_TABLE_NAME = 'llm_ranking' AND NOT rank_member_ok(NEW.posting_code, NEW.application_id) THEN
    RAISE EXCEPTION 'RANK_NOT_RECOMMEND: application % 이 공고 % 의 recommend 보고서가 아닙니다', NEW.application_id, NEW.posting_code;
  END IF;
  IF TG_TABLE_NAME = 'llm_ranking_run' AND NEW.application_id IS NOT NULL
     AND NOT rank_member_ok(NEW.posting_code, NEW.application_id) THEN
    RAISE EXCEPTION 'RANK_NOT_RECOMMEND: application % 이 공고 % 의 recommend 보고서가 아닙니다', NEW.application_id, NEW.posting_code;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER llm_ranking_guard BEFORE INSERT OR UPDATE OR DELETE ON llm_ranking
  FOR EACH ROW EXECUTE FUNCTION guard_llm_ranking();
CREATE TRIGGER llm_ranking_run_guard BEFORE INSERT OR UPDATE OR DELETE ON llm_ranking_run
  FOR EACH ROW EXECUTE FUNCTION guard_llm_ranking();

-- 최종 결정 (0026 함수 + 순위 확정 D23)
CREATE OR REPLACE FUNCTION guard_final_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text; post text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'DECISION_APPEND_ONLY: 최종 결정 기록은 고치거나 지우지 않습니다 (새 결정을 넣으세요)';
  END IF;
  SELECT status, posting_code INTO st, post FROM applications WHERE application_id = NEW.application_id;
  IF st <> 'report_ready' THEN
    RAISE EXCEPTION 'DECISION_WRONG_STATUS: application % 상태 % 에는 최종 결정을 넣을 수 없습니다', NEW.application_id, st;
  END IF;
  IF NEW.report_id IS NULL OR NOT EXISTS (SELECT 1 FROM final_report
       WHERE report_id = NEW.report_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_STALE_REPORT: 보고서 % 은 application % 의 보고서가 아닙니다', NEW.report_id, NEW.application_id;
  END IF;
  IF NOT posting_eval_complete(post) THEN
    RAISE EXCEPTION 'POSTING_EVAL_INCOMPLETE: 공고 % 에 아직 평가 중인 지원자가 있습니다', post;
  END IF;
  IF NOT posting_rank_final(post) THEN
    RAISE EXCEPTION 'POSTING_RANK_NOT_FINAL: 공고 % 의 순위 확정 패스가 끝나지 않았습니다', post;
  END IF;
  IF NEW.interview_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM interview_session
       WHERE session_id = NEW.interview_session_id AND application_id = NEW.application_id)
     OR NEW.coding_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM coding_session
       WHERE session_id = NEW.coding_session_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_OTHER_SESSION: 참고한 세션이 application % 의 것이 아닙니다', NEW.application_id;
  END IF;
  SELECT rank_in_posting, preliminary INTO NEW.rank_at_decision, NEW.preliminary_at_decision
    FROM v_final_ranking WHERE application_id = NEW.application_id;     -- 결정 당시 사본 (새 뷰 기준)
  RETURN NEW;
END $$;
