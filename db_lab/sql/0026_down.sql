-- 0026 되돌리기 (응시 안내·장치 점검·안내 기록·정책 표가 지워진다. invite_sent → coding_waiting, no_show → withdrawn)
INSERT INTO status_transitions VALUES ('invite_sent','coding_waiting','0026 되돌리기 (임시)'), ('no_show','withdrawn','0026 되돌리기 (임시)')
  ON CONFLICT DO NOTHING;
UPDATE applications SET status = 'coding_waiting' WHERE status = 'invite_sent';
UPDATE applications SET status = 'withdrawn' WHERE status = 'no_show';
DELETE FROM status_transitions WHERE from_status IN ('invite_sent','no_show') OR to_status IN ('invite_sent','no_show');
INSERT INTO status_transitions VALUES
 ('coding_waiting', 'scheduled', '코딩 테스트 일정 입력됨'),
 ('scheduled',      'coding',    '그날 코딩 테스트 시작') ON CONFLICT DO NOTHING;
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
  IF NEW.status = 'report_ready' AND NOT EXISTS (
       SELECT 1 FROM final_report WHERE application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'STATUS_NEEDS_REPORT: 종합 보고서가 없습니다';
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
  IF st <> 'report_ready' THEN
    RAISE EXCEPTION 'DECISION_WRONG_STATUS: application % 상태 % 에는 최종 결정을 넣을 수 없습니다', NEW.application_id, st;
  END IF;
  IF NEW.report_id IS NULL OR NOT EXISTS (SELECT 1 FROM final_report
       WHERE report_id = NEW.report_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_STALE_REPORT: 보고서 % 은 application % 의 보고서가 아닙니다', NEW.report_id, NEW.application_id;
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
         AND a.status IN ('screen_passed','coding_waiting','scheduled','coding','interview','report_ready','final_pass','final_fail')) THEN
    RAISE EXCEPTION 'POST_PASS_BEFORE_PASS: application % 은 1차 합격(담당관 결정) 전입니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION guard_coding_session() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st NOT IN ('scheduled','coding') THEN
    RAISE EXCEPTION 'CODING_SESSION_STATUS: application % 상태 % 에서는 코딩 세션을 만들 수 없습니다', NEW.application_id, st;
  END IF;
  RETURN NEW;
END $$;
DROP VIEW v_retention_due, v_notice_due, v_hold_expired, v_invite_expired, v_posting_eval_status, v_final_ranking;
DROP FUNCTION posting_eval_complete(text);
DROP TABLE applicant_notice, device_check, coding_invite, hiring_policy;
DROP FUNCTION guard_applicant_notice(), guard_device_check(), guard_coding_invite();
ALTER TABLE final_decisions DROP COLUMN rank_at_decision, DROP COLUMN preliminary_at_decision;
ALTER TABLE job_postings DROP COLUMN headcount, DROP COLUMN headcount_note;
ALTER TABLE applications DROP COLUMN retain_until;
COMMENT ON TABLE schedules IS NULL;
COMMENT ON TABLE schedule_changes IS NULL;
COMMENT ON COLUMN interview_session.retain_until IS NULL;
ALTER TABLE applications DROP CONSTRAINT applications_status_check;
ALTER TABLE applications ADD CONSTRAINT applications_status_check CHECK (status IN (
  'submitted', 'screen_failed', 'screen_rejected', 'screen_passed', 'coding_waiting', 'scheduled',
  'coding', 'interview', 'report_ready', 'final_pass', 'final_fail', 'withdrawn'));
