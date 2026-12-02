-- 0030 되돌리기 (마감 날짜·재량 마감 칸이 지워진다. coding·interview → no_show 건은 남지만 새로 못 만듦)
CREATE OR REPLACE FUNCTION guard_coding_invite() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
    IF st NOT IN ('coding_waiting', 'invite_sent') THEN
      RAISE EXCEPTION 'INVITE_WRONG_STATUS: application % 상태 % 에서는 응시 안내를 보낼 수 없습니다', NEW.application_id, st;
    END IF;
    NEW.expires_at := NEW.sent_at + make_interval(days => (SELECT invite_days FROM hiring_policy));
  ELSIF NEW.expires_at IS DISTINCT FROM OLD.expires_at OR NEW.sent_at IS DISTINCT FROM OLD.sent_at
        OR NEW.token_hash IS DISTINCT FROM OLD.token_hash OR NEW.application_id IS DISTINCT FROM OLD.application_id THEN
    RAISE EXCEPTION 'INVITE_IMMUTABLE: 발송 시각·만료·토큰은 고치지 않습니다 (used_at·revoked_at만)';
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION guard_device_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ex timestamptz; rv timestamptz;
BEGIN
  IF NEW.try_no > (SELECT device_tries FROM hiring_policy) THEN
    RAISE EXCEPTION 'DEVICE_TRIES: 장치 점검은 %회까지입니다', (SELECT device_tries FROM hiring_policy);
  END IF;
  SELECT expires_at, revoked_at INTO ex, rv FROM coding_invite WHERE invite_id = NEW.invite_id;
  IF rv IS NOT NULL OR NEW.checked_at > ex THEN
    RAISE EXCEPTION 'INVITE_EXPIRED: 응시 링크 % 은 만료되었거나 무효입니다', NEW.invite_id;
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION guard_coding_session() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st NOT IN ('invite_sent','coding') THEN
    RAISE EXCEPTION 'CODING_SESSION_STATUS: application % 상태 % 에서는 코딩 세션을 만들 수 없습니다', NEW.application_id, st;
  END IF;
  IF st = 'invite_sent' AND NOT EXISTS (SELECT 1 FROM coding_invite WHERE application_id = NEW.application_id
                                          AND revoked_at IS NULL AND expires_at >= now()) THEN
    RAISE EXCEPTION 'INVITE_EXPIRED: application % 의 응시 링크가 만료되었거나 없습니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION guard_status_transition() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d text; need text; ex timestamptz;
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
  IF NEW.status IN ('invite_sent', 'coding', 'no_show') AND OLD.status IN ('coding_waiting', 'invite_sent') THEN
    SELECT expires_at INTO ex FROM coding_invite WHERE application_id = NEW.application_id AND revoked_at IS NULL;
    IF ex IS NULL THEN
      RAISE EXCEPTION 'STATUS_NEEDS_INVITE: 살아 있는 응시 안내가 없습니다';
    END IF;
    IF NEW.status = 'coding' AND ex < now() THEN
      RAISE EXCEPTION 'INVITE_EXPIRED: 응시 기한(%)이 지났습니다', ex;
    END IF;
    IF NEW.status = 'no_show' AND ex >= now() THEN
      RAISE EXCEPTION 'NO_SHOW_BEFORE_DEADLINE: 응시 기한(%) 전에는 불참 처리할 수 없습니다', ex;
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
  -- 보관 기한: 불합격·불참이 되면 지금 + retain_days (최종 합격·철회는 정책 미정이라 비움)
  IF NEW.status IN ('screen_rejected', 'final_fail', 'no_show') THEN
    NEW.retain_until := now() + make_interval(days => (SELECT retain_days FROM hiring_policy));
  END IF;
  RETURN NEW;
END $$;
DROP VIEW v_posting_close_due;
CREATE OR REPLACE VIEW v_invite_expired AS
SELECT a.application_id, a.posting_code, i.invite_id, i.sent_at, i.expires_at,
       (SELECT count(*) FROM device_check d WHERE d.invite_id = i.invite_id AND NOT d.ok) AS device_failures
FROM applications a JOIN coding_invite i ON i.application_id = a.application_id AND i.revoked_at IS NULL
WHERE a.status = 'invite_sent' AND i.expires_at < now();

DROP VIEW v_posting_eval_status;
CREATE OR REPLACE FUNCTION posting_eval_complete(p_posting text) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT NOT EXISTS (SELECT 1 FROM applications
                     WHERE posting_code = p_posting AND status IN ('invite_sent','coding','interview'))
$$;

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

ALTER TABLE device_check DROP COLUMN phase;
DELETE FROM status_transitions WHERE to_status = 'no_show' AND from_status IN ('coding','interview');
DROP TRIGGER job_postings_close_guard ON job_postings;
DROP FUNCTION guard_posting_close(), invite_expiry(bigint), posting_closed(text, timestamptz), posting_closed_at(text);
ALTER TABLE job_postings DROP CONSTRAINT job_postings_dates, DROP CONSTRAINT job_postings_closed_by;
ALTER TABLE job_postings DROP COLUMN apply_until, DROP COLUMN close_at, DROP COLUMN closed_at, DROP COLUMN closed_by, DROP COLUMN close_reason;
