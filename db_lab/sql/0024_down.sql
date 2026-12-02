-- 0024 되돌리기 (화상 기록·최종 결정이 모두 지워진다)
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
DROP VIEW v_latest_final_decision, v_interview_confidential_external;
DROP TABLE final_decisions, interview_context_eval, interview_llm_call, interview_result, interview_eval, interview_evidence, interview_turn, interview_session;
DROP FUNCTION guard_final_decision(), guard_interview_turn_route(), guard_interview_evidence(), guard_interview_session();
DELETE FROM retrieval_pairs WHERE phase = 'interview';
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_phase_check;
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_phase_check CHECK (phase IN ('screening','post_pass'));
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_filter_by_check;
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_filter_by_check CHECK (filter_by <@ ARRAY['dept','level','topic']);
