-- 0017 되돌리기 (결정 기록·일정은 지워진다. 새 상태 값을 쓰는 지원 건이 있으면 멈춤)
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM applications WHERE status IN ('screen_rejected','coding_waiting','scheduled')) THEN
    RAISE EXCEPTION 'STATUS_IN_USE: screen_rejected·coding_waiting·scheduled 상태 지원 건이 있어 되돌리지 않습니다';
  END IF;
END $$;
DROP VIEW v_screening_display;
CREATE OR REPLACE FUNCTION guard_post_pass_unit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.phase = 'post_pass' AND NOT EXISTS (
       SELECT 1 FROM applications
       WHERE application_id = NEW.application_id
         AND status IN ('screen_passed','coding','interview','final_pass','final_fail')) THEN
    RAISE EXCEPTION 'POST_PASS_BEFORE_PASS: application % 은 1차 합격 전입니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER applications_insert_status ON applications;
DROP FUNCTION guard_application_insert();
DROP TRIGGER applications_status_transition ON applications;
DROP FUNCTION guard_status_transition();
DROP TABLE schedule_changes;
DROP TABLE schedules;
DROP FUNCTION guard_schedule();
DROP VIEW v_latest_decision;
DROP TABLE screening_decisions;
DROP FUNCTION guard_screening_decision();
DROP TABLE status_transitions;
ALTER TABLE applications DROP CONSTRAINT applications_status_check;
ALTER TABLE applications ADD CONSTRAINT applications_status_check CHECK (status IN
  ('submitted','screen_failed','screen_passed','coding','interview','final_pass','final_fail','withdrawn'));
