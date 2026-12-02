-- 11-08 14:50 계정주 (R1): AI 결론 보류는 웹에서 빈칸
--   conclusion_display = recommend→'추천', not_recommend→'비추천', hold·NULL(실패)→'' (빈칸)
--   원값 conclusion·conclusion_reason은 '상세'(검색 수치와 같은 곳)에서만 → 칸 이름 detail_* 로 구분
--   담당관 결정 hold(screening_decisions)는 이 규칙과 별개: latest_decision 그대로 표시
DROP VIEW v_screening_display;
CREATE VIEW v_screening_display AS
SELECT e.evaluation_id, e.application_id, a.posting_code, a.status,
       CASE e.conclusion WHEN 'recommend' THEN '추천' WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       e.opinion -> 'strength_summary'    AS strength_summary,
       e.opinion -> 'conclusion_evidence' AS conclusion_evidence,
       e.opinion -> 'conclusion_llm'      AS conclusion_llm,
       e.opinion -> 'project_fit'         AS project_fit,
       e.opinion -> 'award_cert_opinion'  AS award_cert_opinion,
       e.verify_status, e.prompt_version, e.llm_model, e.created_at,
       d.decision AS latest_decision, d.decided_by, d.decided_at,
       e.conclusion        AS detail_conclusion,          -- 상세 보기 전용
       e.conclusion_reason AS detail_conclusion_reason    -- 상세 보기 전용
FROM screening_evaluations e
JOIN applications a USING (application_id)
LEFT JOIN v_latest_decision d USING (application_id);
COMMENT ON COLUMN v_screening_display.conclusion_display IS '기본 화면: 추천/비추천, 보류·실패는 빈칸 (11-08 14:50 R1)';
COMMENT ON COLUMN v_screening_display.detail_conclusion IS '상세 보기 전용: AI 결론 원값 recommend/not_recommend/hold/NULL(실패)';
COMMENT ON COLUMN v_screening_display.detail_conclusion_reason IS '상세 보기 전용: AI 결론 이유 (hold면 필수)';
COMMENT ON COLUMN v_screening_display.latest_decision IS '담당관 결정 pass/reject/hold — 담당관 본인 기록, 그대로 표시';
