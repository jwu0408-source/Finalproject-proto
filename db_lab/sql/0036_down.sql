-- 0036 되돌리기. 접속 신호 기록이 있으면 지우지 않고 멈춘다. 0035의 v_posting_close_due(last_activity_at)로 복원한다.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM exam_heartbeat) THEN
    RAISE EXCEPTION 'DOWN_0036_HAS_DATA: 응시 접속 신호 기록이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
DROP VIEW v_posting_close_due;
CREATE VIEW v_posting_close_due AS
SELECT a.posting_code, posting_closed_at(a.posting_code) AS closed_at, a.application_id, a.status,
       CASE a.status
         WHEN 'coding' THEN
           (SELECT greatest(cs.started_at,
                            (SELECT max(sub.submitted_at) FROM coding_submission sub JOIN coding_attempt at2 USING (attempt_id) WHERE at2.session_id = cs.session_id),
                            (SELECT max(at3.started_at) FROM coding_attempt at3 WHERE at3.session_id = cs.session_id))
            FROM coding_session cs WHERE cs.application_id = a.application_id AND cs.ended_at IS NULL)
         WHEN 'interview' THEN
           (SELECT greatest(s.started_at, (SELECT max(t.created_at) FROM interview_turn t WHERE t.session_id = s.session_id))
            FROM interview_session s WHERE s.application_id = a.application_id AND s.status = 'running')
       END AS last_activity_at
FROM applications a
WHERE a.status IN ('invite_sent', 'coding', 'interview') AND posting_closed(a.posting_code);
COMMENT ON VIEW v_posting_close_due IS '마감됐는데 응시 중 건이 남은 공고의 멈춘 건 (0030). last_activity_at(0035) = 진행 중 세션의 최근 활동, 스케줄러가 활동 중인 건은 이번에 제외한다';
DROP TABLE exam_heartbeat;
