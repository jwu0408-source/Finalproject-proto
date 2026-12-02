-- 0018 되돌리기: 0017 화면용 뷰로
DROP VIEW v_screening_display;
CREATE VIEW v_screening_display AS
SELECT e.evaluation_id, e.application_id, a.posting_code, a.status,
       e.conclusion, e.conclusion_reason,
       e.opinion -> 'strength_summary'    AS strength_summary,
       e.opinion -> 'conclusion_evidence' AS conclusion_evidence,
       e.opinion -> 'conclusion_llm'      AS conclusion_llm,
       e.opinion -> 'project_fit'         AS project_fit,
       e.opinion -> 'award_cert_opinion'  AS award_cert_opinion,
       e.verify_status, e.prompt_version, e.llm_model, e.created_at,
       d.decision AS latest_decision, d.decided_by, d.decided_at
FROM screening_evaluations e
JOIN applications a USING (application_id)
LEFT JOIN v_latest_decision d USING (application_id);
