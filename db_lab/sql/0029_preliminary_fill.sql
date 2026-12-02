-- 0029 예비 합격자 충원 미달 + 3번 등급 검사 (계정주 11-11 15:02)
-- 예비 = 추천(LLM 상위) 먼저. 모자라면 차순위 = 추천 아님 AND (q3_scaled > fill_score_min OR tech_score > fill_score_min),
--   결론 순 hold → extra_interview → not_recommend, 같은 결론 안 gate_pass 먼저, 그다음 score_rank. 남으면 빈칸.
-- 결론 NULL(보고서 지연)은 충원 대상 아님(결론 순서 목록에 없음).
-- 같은 판: 3번 배정 문제 등급 = coding_result.q3_grade 검사 (코딩 세션 14:35: 항상 같음, 다르면 적재 오류)

ALTER TABLE hiring_policy ADD COLUMN fill_score_min numeric(5,2) NOT NULL DEFAULT 75 CHECK (fill_score_min BETWEEN 0 AND 100);
ALTER TABLE final_decisions ADD COLUMN preliminary_reason_at_decision jsonb;

DROP VIEW v_posting_eval_status;
DROP VIEW v_final_ranking;
CREATE VIEW v_final_ranking AS
WITH base AS (
  SELECT p.hrq_doc, h.title AS dept_title, p.job_family, f.name AS job_family_name, p.topic,
         a.posting_code, p.title AS posting_title, p.headcount,
         r.application_id, a.candidate_id, a.status, r.report_id, r.conclusion, r.created_at AS report_at,
         cr.q3_scaled AS coding_q3_score, ir.tech_score,
         q3.grade AS coding_q3_grade, g.min_q3 AS gate_coding_min,
         coalesce(cr.q3_scaled >= g.min_q3 AND ir.tech_score >= pol.gate_tech, false) AS gate_pass,
         l.position AS llm_position, l.source AS llm_source, l.version AS llm_version,
         pol.preliminary_top, pol.fill_score_min
  FROM final_report r
  JOIN applications a USING (application_id)
  JOIN job_postings p USING (posting_code)
  JOIN job_families f ON f.code = p.job_family
  LEFT JOIN company_docs h ON h.doc_id = p.hrq_doc
  LEFT JOIN interview_result ir ON ir.session_id = r.interview_session_id
  LEFT JOIN coding_session cs ON cs.application_id = r.application_id
  LEFT JOIN coding_result cr ON cr.session_id = cs.session_id
  LEFT JOIN LATERAL (SELECT p3.grade FROM coding_attempt t JOIN coding_problem p3 USING (problem_id, version)
                     WHERE t.session_id = cs.session_id AND t.slot = 3) q3 ON true
  LEFT JOIN gate_coding_by_grade g ON g.grade = q3.grade
  LEFT JOIN v_llm_ranking_latest l ON l.posting_code = a.posting_code AND l.application_id = r.application_id
                                  AND r.conclusion = 'recommend'
  CROSS JOIN hiring_policy pol
), ranked AS (
  SELECT b.*,
         row_number() OVER (PARTITION BY posting_code
                            ORDER BY coding_q3_score DESC NULLS LAST, tech_score DESC NULLS LAST, report_at, application_id) AS score_rank,
         CASE WHEN conclusion = 'recommend' AND llm_position IS NOT NULL THEN 0
              WHEN conclusion = 'recommend' THEN 1 ELSE 2 END AS grp,
         -- 충원 후보: 추천 아님(보류·추가 면접·비추천) 그리고 코딩 3번 또는 화상이 fill_score_min 초과
         (conclusion IN ('hold','extra_interview','not_recommend')
          AND (coding_q3_score > fill_score_min OR tech_score > fill_score_min)) AS fill_ok,
         CASE conclusion WHEN 'hold' THEN 1 WHEN 'extra_interview' THEN 2 WHEN 'not_recommend' THEN 3 END AS concl_ord
  FROM base b
), filled AS (
  SELECT r.*,
         count(*) FILTER (WHERE grp = 0 AND llm_position <= preliminary_top) OVER (PARTITION BY posting_code) AS rec_n,
         CASE WHEN fill_ok THEN row_number() OVER (PARTITION BY posting_code, fill_ok
                                                   ORDER BY concl_ord, gate_pass DESC, score_rank) END AS fill_order
  FROM ranked r
), marked AS (
  SELECT f.*,
         CASE WHEN grp = 0 AND llm_position <= preliminary_top THEN llm_position
              WHEN fill_ok AND fill_order <= preliminary_top - rec_n THEN rec_n + fill_order END AS prelim_order
  FROM filled f
)
SELECT hrq_doc, dept_title, job_family, job_family_name, topic, posting_code, posting_title, headcount,
       application_id, candidate_id, status, report_id, conclusion,
       CASE conclusion WHEN 'recommend' THEN '추천' WHEN 'extra_interview' THEN '추가 면접'
                       WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       coding_q3_score, coding_q3_grade, gate_coding_min, tech_score, gate_pass,
       row_number() OVER (PARTITION BY posting_code ORDER BY grp, llm_position, score_rank)::smallint AS rank_in_posting,
       CASE grp WHEN 0 THEN llm_source WHEN 1 THEN 'pending' ELSE 'score' END AS rank_source,   -- pending = '순위 대기'
       llm_version, score_rank::smallint AS score_rank,                                         -- score_rank = 상세 비교용
       (prelim_order IS NOT NULL) AS preliminary,                                               -- 표시 라벨, 상태 아님
       prelim_order::smallint AS preliminary_order,                                             -- 예비 명단 안 순서 (추천 먼저, 충원 뒤)
       CASE WHEN prelim_order IS NULL THEN NULL
            WHEN grp = 0 THEN jsonb_build_object('kind', 'recommend', 'llm_position', llm_position)
            ELSE jsonb_build_object('kind', 'shortfall_fill', 'conclusion', conclusion, 'gate_pass', gate_pass,
                   'over', to_jsonb(array_remove(ARRAY[
                       CASE WHEN coding_q3_score > fill_score_min THEN 'coding' END,
                       CASE WHEN tech_score > fill_score_min THEN 'tech' END], NULL)),
                   'fill_score_min', fill_score_min)
       END AS preliminary_reason,
       report_at
FROM marked;
COMMENT ON VIEW v_final_ranking IS '평가 목록: recommend = LLM 순위(D21·D22), 그 밖 = 점수 순으로 아래. 예비 = LLM 상위 n, 모자라면 충원(추천 아님 + 코딩 3번 또는 화상 > fill_score_min, 보류 → 추가 면접 → 비추천, gate_pass 먼저, score_rank), 남으면 빈칸(15:02). gate_pass = D17(0028 등급별). 합산 없음';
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
  SELECT rank_in_posting, preliminary, preliminary_reason
    INTO NEW.rank_at_decision, NEW.preliminary_at_decision, NEW.preliminary_reason_at_decision
    FROM v_final_ranking WHERE application_id = NEW.application_id;     -- 결정 당시 사본 (0029: 예비 이유 포함)
  RETURN NEW;
END $$;

-- 3번 등급 검사: 배정 문제 grade = coding_result.q3_grade (둘 다 있을 때)
CREATE FUNCTION guard_q3_grade() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE pg text; rg text; sid bigint;
BEGIN
  IF TG_TABLE_NAME = 'coding_attempt' THEN
    IF NEW.slot <> 3 THEN RETURN NEW; END IF;
    sid := NEW.session_id;
    SELECT grade INTO pg FROM coding_problem WHERE problem_id = NEW.problem_id AND version = NEW.version;
    SELECT q3_grade INTO rg FROM coding_result WHERE session_id = sid;
  ELSE
    sid := NEW.session_id; rg := NEW.q3_grade;
    SELECT p.grade INTO pg FROM coding_attempt t JOIN coding_problem p USING (problem_id, version)
     WHERE t.session_id = sid AND t.slot = 3;
  END IF;
  IF pg IS NOT NULL AND rg IS NOT NULL AND pg <> rg THEN
    RAISE EXCEPTION 'Q3_GRADE_MISMATCH: 세션 % 3번 배정 문제 등급 % ≠ coding_result.q3_grade %', sid, pg, rg;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER coding_attempt_q3_grade BEFORE INSERT OR UPDATE ON coding_attempt FOR EACH ROW EXECUTE FUNCTION guard_q3_grade();
CREATE TRIGGER coding_result_q3_grade BEFORE INSERT OR UPDATE ON coding_result FOR EACH ROW EXECUTE FUNCTION guard_q3_grade();
