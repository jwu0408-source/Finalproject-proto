-- 0028 되돌리기 (등급별 기준 → 일괄 70)
DROP VIEW v_posting_eval_status;
DROP VIEW v_final_ranking;
ALTER TABLE hiring_policy ADD COLUMN gate_coding numeric(5,2) NOT NULL DEFAULT 70 CHECK (gate_coding BETWEEN 0 AND 100);
DROP TABLE gate_coding_by_grade;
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

