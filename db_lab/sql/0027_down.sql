-- 0027 되돌리기 (순위 비교·LLM 순위 판이 지워진다. 이력서 근거 resume_skill·resume_essay 행도 지운다)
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
  IF NEW.interview_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM interview_session
       WHERE session_id = NEW.interview_session_id AND application_id = NEW.application_id)
     OR NEW.coding_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM coding_session
       WHERE session_id = NEW.coding_session_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_OTHER_SESSION: 참고한 세션이 application % 의 것이 아닙니다', NEW.application_id;
  END IF;
  SELECT rank_in_posting, preliminary INTO NEW.rank_at_decision, NEW.preliminary_at_decision
    FROM v_final_ranking WHERE application_id = NEW.application_id;     -- 결정 당시 사본 (입력값은 덮어씀)
  RETURN NEW;
END $$;
DROP VIEW v_posting_eval_status, v_final_ranking;
CREATE VIEW v_final_ranking AS
WITH base AS (
  SELECT p.hrq_doc, h.title AS dept_title, p.job_family, f.name AS job_family_name, p.topic,
         a.posting_code, p.title AS posting_title, p.headcount,
         r.application_id, a.candidate_id, a.status, r.report_id, r.conclusion, r.created_at AS report_at,
         cr.q3_scaled AS coding_q3_score, ir.tech_score,
         coalesce(cr.q3_scaled >= pol.gate_coding AND ir.tech_score >= pol.gate_tech, false) AS gate_pass,
         pol.preliminary_top
  FROM final_report r
  JOIN applications a USING (application_id)
  JOIN job_postings p USING (posting_code)
  JOIN job_families f ON f.code = p.job_family
  LEFT JOIN company_docs h ON h.doc_id = p.hrq_doc
  LEFT JOIN interview_result ir ON ir.session_id = r.interview_session_id
  LEFT JOIN coding_session cs ON cs.application_id = r.application_id
  LEFT JOIN coding_result cr ON cr.session_id = cs.session_id
  CROSS JOIN hiring_policy pol
), ranked AS (
  SELECT b.*,
         row_number() OVER (PARTITION BY posting_code
                            ORDER BY coding_q3_score DESC NULLS LAST, tech_score DESC NULLS LAST, report_at, application_id) AS rank_in_posting,
         CASE WHEN conclusion = 'recommend' THEN
              row_number() OVER (PARTITION BY posting_code, (conclusion = 'recommend')
                                 ORDER BY coding_q3_score DESC NULLS LAST, tech_score DESC NULLS LAST, report_at, application_id)
         END AS rank_in_recommend
  FROM base b
)
SELECT hrq_doc, dept_title, job_family, job_family_name, topic, posting_code, posting_title, headcount,
       application_id, candidate_id, status, report_id, conclusion,
       CASE conclusion WHEN 'recommend' THEN '추천' WHEN 'extra_interview' THEN '추가 면접'
                       WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       coding_q3_score, tech_score, gate_pass, rank_in_posting::smallint AS rank_in_posting,
       coalesce(rank_in_recommend <= preliminary_top, false) AS preliminary,   -- 표시 라벨, 상태 아님 (D19)
       report_at
FROM ranked;

CREATE VIEW v_posting_eval_status AS
SELECT p.posting_code, p.title, p.hrq_doc, p.headcount,
       count(*) FILTER (WHERE a.status IN ('invite_sent','coding','interview')) AS in_progress,
       count(*) FILTER (WHERE a.status = 'report_ready')                    AS report_ready,
       count(*) FILTER (WHERE a.status IN ('final_pass','final_fail'))      AS decided,
       count(*) FILTER (WHERE a.status = 'no_show')                         AS no_show,
       posting_eval_complete(p.posting_code)                                AS complete
FROM job_postings p LEFT JOIN applications a USING (posting_code)
GROUP BY p.posting_code, p.title, p.hrq_doc, p.headcount;

COMMENT ON VIEW v_final_ranking IS '평가 목록 (D18): 부서(HRQ) → 공고, 코딩 3번 ↓ → tech_score ↓ → 보고서 시각 ↑. preliminary = recommend 중 상위 n (표시 라벨). gate_pass = D17 점수 기준. 합산 없음';

DROP FUNCTION posting_rank_final(text);
DROP VIEW v_llm_ranking_latest;
DROP TABLE llm_ranking, llm_ranking_run, rank_comparison;
DROP FUNCTION guard_llm_ranking(), guard_rank_comparison(), rank_member_ok(text, bigint);
ALTER TABLE final_report_ref DISABLE TRIGGER final_report_ref_guard;
DELETE FROM final_report_ref WHERE src IN ('resume_skill','resume_essay');
ALTER TABLE final_report_ref ENABLE TRIGGER final_report_ref_guard;
ALTER TABLE final_report_ref DROP CONSTRAINT final_report_ref_src_check;
ALTER TABLE final_report_ref ADD CONSTRAINT final_report_ref_src_check CHECK (src IN ('turn','coding','screening','resume'));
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
    WHEN 'resume' THEN NEW.ref_id ~ '^[0-9]+$' AND EXISTS (
         SELECT 1 FROM resume_text_units WHERE application_id = app AND unit_id = NEW.ref_id::bigint)
  END;
  IF NOT coalesce(ok, false) THEN
    RAISE EXCEPTION 'REPORT_REF_SCOPE: % % 은 application % 의 기록이 아닙니다', NEW.src, NEW.ref_id, app;
  END IF;
  RETURN NEW;
END $$;
