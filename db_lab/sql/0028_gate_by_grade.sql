-- 0028 코딩 추천 기준(gate_coding) 등급별 (11-11 14:1x 계정주, 종합 TRD 세션 전달, 메인 TRD 3.11)
-- 근거(코딩 세션 11-11): q3_scaled = 등급 시작 + 40 × 통과율 → 등급별 최고점 L5 100·L4 85·L3 70·L2 55·L1 40.
-- 일괄 70이면 L1·L2는 추천 불가 → 등급별 기준: L1 40(통과율 100%) · L2 51(90%) · L3·L4·L5 60. tech_score ≥ 70 그대로.
-- 등급 = 3번에 배정된 문제의 coding_problem.grade. 점수·등급 없음 = 미충족.

CREATE TABLE gate_coding_by_grade (
  grade  text PRIMARY KEY CHECK (grade IN ('L1','L2','L3','L4','L5')),
  min_q3 numeric(5,2) NOT NULL CHECK (min_q3 BETWEEN 0 AND 100),
  note   text
);
INSERT INTO gate_coding_by_grade VALUES
 ('L1', 40, '통과율 100% (등급 최고점 40)'),
 ('L2', 51, '통과율 90% (등급 최고점 55)'),
 ('L3', 60, '통과율 75% (등급 최고점 70)'),
 ('L4', 60, '통과율 37.5% (등급 최고점 85)'),
 ('L5', 60, '통과율 0%도 충족 (등급 최고점 100, 계정주 확인)');
COMMENT ON TABLE gate_coding_by_grade IS '코딩 3번 추천 기준(D17, 11-11 14:1x 등급별). hiring_policy와 같은 정책 값, 등급마다 1행';

-- [대체됨: hiring_policy.gate_coding 일괄 70]
DROP VIEW v_posting_eval_status;
DROP VIEW v_final_ranking;
ALTER TABLE hiring_policy DROP COLUMN gate_coding;

CREATE VIEW v_final_ranking AS
WITH base AS (
  SELECT p.hrq_doc, h.title AS dept_title, p.job_family, f.name AS job_family_name, p.topic,
         a.posting_code, p.title AS posting_title, p.headcount,
         r.application_id, a.candidate_id, a.status, r.report_id, r.conclusion, r.created_at AS report_at,
         cr.q3_scaled AS coding_q3_score, ir.tech_score,
         q3.grade AS coding_q3_grade, g.min_q3 AS gate_coding_min,
         coalesce(cr.q3_scaled >= g.min_q3 AND ir.tech_score >= pol.gate_tech, false) AS gate_pass,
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
              WHEN conclusion = 'recommend' THEN 1 ELSE 2 END AS grp
  FROM base b
)
SELECT hrq_doc, dept_title, job_family, job_family_name, topic, posting_code, posting_title, headcount,
       application_id, candidate_id, status, report_id, conclusion,
       CASE conclusion WHEN 'recommend' THEN '추천' WHEN 'extra_interview' THEN '추가 면접'
                       WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       coding_q3_score, coding_q3_grade, gate_coding_min, tech_score, gate_pass,
       row_number() OVER (PARTITION BY posting_code ORDER BY grp, llm_position, score_rank)::smallint AS rank_in_posting,
       CASE grp WHEN 0 THEN llm_source WHEN 1 THEN 'pending' ELSE 'score' END AS rank_source,   -- pending = '순위 대기'
       llm_version, score_rank::smallint AS score_rank,                                         -- score_rank = 상세 비교용
       (grp = 0 AND llm_position <= preliminary_top) AS preliminary,                            -- 표시 라벨, 상태 아님
       report_at
FROM ranked;
COMMENT ON VIEW v_final_ranking IS '평가 목록: recommend = LLM 순위(D21·D22), 그 밖 = 점수 순으로 아래. preliminary = LLM 상위 n(D19). score_rank = 점수 순(참고). gate_pass = D17 (코딩은 3번 문제 등급별 기준, 0028). 합산 없음';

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

