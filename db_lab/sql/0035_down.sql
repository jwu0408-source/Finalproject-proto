-- 0035 되돌리기. 응시 기간·연장 기록·공고 출처·잠정값·코딩 오류 기록이 쓰이고 있으면 지우지 않고 멈춘다.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM job_postings WHERE exam_from IS NOT NULL OR source <> 'manual')
     OR EXISTS (SELECT 1 FROM exam_window_log)
     OR EXISTS (SELECT 1 FROM coding_session WHERE error_at IS NOT NULL)
     OR EXISTS (SELECT 1 FROM hiring_policy WHERE expected_minutes <> 150 OR expected_minutes_note <> '잠정값: 코딩 시험 시간 확인 필요') THEN
    RAISE EXCEPTION 'DOWN_0035_HAS_DATA: 응시 기간·연장 기록·공고 출처·예상 소요 시간 변경·코딩 오류 기록이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
DROP VIEW v_exam_system_failure;
DROP VIEW v_posting_close_due;                                   -- 0030 정의로 복원(칸을 줄이므로 DROP 후 다시 만든다)
CREATE VIEW v_posting_close_due AS
SELECT a.posting_code, posting_closed_at(a.posting_code) AS closed_at, a.application_id, a.status
FROM applications a
WHERE a.status IN ('invite_sent','coding','interview') AND posting_closed(a.posting_code);
DROP FUNCTION exam_start_state(bigint, timestamptz);
DROP FUNCTION exam_last_start_at(bigint);
-- 0030 정의로 복원
CREATE OR REPLACE FUNCTION invite_expiry(p_invite bigint) RETURNS timestamptz LANGUAGE sql STABLE AS $$
  SELECT least(i.expires_at, p.closed_at)
  FROM coding_invite i JOIN applications a USING (application_id) JOIN job_postings p USING (posting_code)
  WHERE i.invite_id = p_invite
$$;
CREATE OR REPLACE FUNCTION guard_coding_invite() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
    IF st NOT IN ('coding_waiting', 'invite_sent') THEN
      RAISE EXCEPTION 'INVITE_WRONG_STATUS: application % 상태 % 에서는 응시 안내를 보낼 수 없습니다', NEW.application_id, st;
    END IF;
    IF posting_closed((SELECT posting_code FROM applications WHERE application_id = NEW.application_id), NEW.sent_at) THEN
      RAISE EXCEPTION 'INVITE_POSTING_CLOSED: application % 의 공고가 이미 마감되었습니다', NEW.application_id;
    END IF;
    -- 만료 = min(발송 + invite_days, 전형 마감, 재량 마감)  (0030)
    NEW.expires_at := least(NEW.sent_at + make_interval(days => (SELECT invite_days FROM hiring_policy)),
                            (SELECT posting_closed_at(posting_code) FROM applications WHERE application_id = NEW.application_id));
  ELSIF NEW.expires_at IS DISTINCT FROM OLD.expires_at OR NEW.sent_at IS DISTINCT FROM OLD.sent_at
        OR NEW.token_hash IS DISTINCT FROM OLD.token_hash OR NEW.application_id IS DISTINCT FROM OLD.application_id THEN
    RAISE EXCEPTION 'INVITE_IMMUTABLE: 발송 시각·만료·토큰은 고치지 않습니다 (used_at·revoked_at만)';
  END IF;
  RETURN NEW;
END $$;
ALTER TABLE coding_session DROP CONSTRAINT coding_session_error_pair;
ALTER TABLE coding_session DROP COLUMN error_note;
ALTER TABLE coding_session DROP COLUMN error_at;
ALTER TABLE hiring_policy DROP COLUMN expected_minutes_note;
ALTER TABLE hiring_policy DROP COLUMN expected_minutes;
DROP FUNCTION extend_close_at(text, timestamptz, text, text);
DROP TRIGGER job_postings_exam_window_guard ON job_postings;
DROP FUNCTION guard_exam_window();
DROP TABLE exam_window_log;
DROP FUNCTION guard_exam_window_log();
ALTER TABLE job_postings DROP COLUMN source;
ALTER TABLE job_postings DROP CONSTRAINT job_postings_exam_from;
ALTER TABLE job_postings DROP COLUMN exam_from;
