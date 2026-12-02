-- 0025 되돌리기 (종합 보고서·감정 참고·LLM 감사가 모두 지워진다. report_ready 지원 건은 interview로 돌림)
INSERT INTO status_transitions VALUES ('report_ready', 'interview', '0025 되돌리기 (임시)') ON CONFLICT DO NOTHING;
UPDATE applications SET status = 'interview' WHERE status = 'report_ready';
DELETE FROM status_transitions WHERE from_status = 'report_ready' OR to_status = 'report_ready';
INSERT INTO status_transitions VALUES
 ('interview', 'final_pass', '최종 합격'),
 ('interview', 'final_fail', '최종 불합격') ON CONFLICT DO NOTHING;
CREATE OR REPLACE FUNCTION guard_status_transition() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d text; need text;
BEGIN
  IF NEW.status = OLD.status THEN
    RETURN NEW;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM status_transitions WHERE from_status = OLD.status AND to_status = NEW.status) THEN
    RAISE EXCEPTION 'STATUS_TRANSITION: application % 은 % → % 로 바꿀 수 없습니다', NEW.application_id, OLD.status, NEW.status;
  END IF;
  IF NEW.status IN ('screen_passed', 'screen_rejected') THEN
    SELECT decision INTO d FROM v_latest_decision WHERE application_id = NEW.application_id;
    need := CASE NEW.status WHEN 'screen_passed' THEN 'pass' ELSE 'reject' END;
    IF d IS DISTINCT FROM need THEN
      RAISE EXCEPTION 'STATUS_NEEDS_DECISION: % 은 담당관 결정(최근 결정 %)이 있어야 합니다', NEW.status, coalesce(d, '없음');
    END IF;
  END IF;
  IF NEW.status IN ('final_pass', 'final_fail') THEN
    SELECT decision INTO d FROM v_latest_final_decision WHERE application_id = NEW.application_id;
    need := CASE NEW.status WHEN 'final_pass' THEN 'pass' ELSE 'reject' END;
    IF d IS DISTINCT FROM need THEN
      RAISE EXCEPTION 'STATUS_NEEDS_DECISION: % 은 담당관 최종 결정(최근 결정 %)이 있어야 합니다', NEW.status, coalesce(d, '없음');
    END IF;
  END IF;
  IF NEW.status = 'scheduled' AND NOT EXISTS (
       SELECT 1 FROM schedules WHERE application_id = NEW.application_id AND kind = 'coding') THEN
    RAISE EXCEPTION 'STATUS_NEEDS_SCHEDULE: 코딩 테스트 일정이 없습니다';
  END IF;
  IF OLD.status = 'scheduled' AND NEW.status = 'coding_waiting' AND EXISTS (
       SELECT 1 FROM schedules WHERE application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'STATUS_SCHEDULE_LEFT: 일정을 먼저 지우세요 (취소 이력이 남음)';
  END IF;
  RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION guard_final_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'DECISION_APPEND_ONLY: 최종 결정 기록은 고치거나 지우지 않습니다 (새 결정을 넣으세요)';
  END IF;
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st <> 'interview' THEN
    RAISE EXCEPTION 'DECISION_WRONG_STATUS: application % 상태 % 에는 최종 결정을 넣을 수 없습니다', NEW.application_id, st;
  END IF;
  IF NEW.interview_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM interview_session
       WHERE session_id = NEW.interview_session_id AND application_id = NEW.application_id)
     OR NEW.coding_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM coding_session
       WHERE session_id = NEW.coding_session_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_OTHER_SESSION: 참고한 세션이 application % 의 것이 아닙니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION guard_post_pass_unit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.phase = 'post_pass' AND NOT EXISTS (
       SELECT 1 FROM applications a JOIN v_latest_decision d USING (application_id)
       WHERE a.application_id = NEW.application_id AND d.decision = 'pass'
         AND a.status IN ('screen_passed','coding_waiting','scheduled','coding','interview','final_pass','final_fail')) THEN
    RAISE EXCEPTION 'POST_PASS_BEFORE_PASS: application % 은 1차 합격(담당관 결정) 전입니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
DROP VIEW v_final_compare, v_final_report_display, v_interview_affect_avg, v_final_confidential_external;
ALTER TABLE final_decisions DROP COLUMN report_id;
DROP TABLE affect_note, interview_affect_value, interview_affect, interview_affect_run, affect_axis,
           final_report_llm_call, final_report_ref, final_report;
DROP FUNCTION guard_affect_run(), guard_interview_affect(), guard_final_report_ref(), guard_final_report();
ALTER TABLE applications DROP CONSTRAINT applications_status_check;
ALTER TABLE applications ADD CONSTRAINT applications_status_check CHECK (status IN (
  'submitted', 'screen_failed', 'screen_rejected', 'screen_passed', 'coding_waiting', 'scheduled',
  'coding', 'interview', 'final_pass', 'final_fail', 'withdrawn'));
