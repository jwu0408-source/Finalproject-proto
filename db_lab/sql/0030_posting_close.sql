-- 0030 공고 마감 날짜·재량 마감 + 장치 점검 위치 칸 (11-11)
-- 아키텍처 11-11 14:23 계정주 '공고 마감 날짜': 마감까지 미응시 = no_show, 마감 날 자동 종료,
--   응시 기한 = min(발송 + 7일, 공고 마감). 담당자 재량 마감(마감 전에 먼저 닫음)도 같은 경로.
-- 계정주 16:5x: 날짜 두 개(지원 마감 apply_until = 1차 시작 기준 / 전형 마감 close_at = 응시 기한·자동 종료 기준)
--   공고 평가 완료 = 마감됨(전형 마감 지남 또는 재량 마감) AND 응시 중(invite_sent·coding·interview) 없음
-- 종합 TRD 세션 ③: device_check 위치는 LangGraph 세션과 맞출 것 → 링크 단위는 그대로, phase 칸만 둠(어디서 점검했는지)

-- ─── 1. 공고 날짜 ──────────────────────────────────────────
ALTER TABLE job_postings ADD COLUMN apply_until timestamptz;    -- 지원 마감 (1차 서류 일괄 시작 기준)
ALTER TABLE job_postings ADD COLUMN close_at   timestamptz;    -- 전형 마감 (응시 기한 상한·자동 종료)
ALTER TABLE job_postings ADD COLUMN closed_at  timestamptz;    -- 담당자 재량 마감 (전형 마감 전에 먼저 닫음)
ALTER TABLE job_postings ADD COLUMN closed_by  text;
ALTER TABLE job_postings ADD COLUMN close_reason text;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_dates CHECK (apply_until IS NULL OR close_at IS NULL OR apply_until < close_at);
ALTER TABLE job_postings ADD CONSTRAINT job_postings_closed_by CHECK (closed_at IS NULL OR btrim(coalesce(closed_by, '')) <> '');
COMMENT ON COLUMN job_postings.close_at IS '전형 마감: 이 시각까지 미응시 = no_show, 응시 링크 만료 상한 (0030)';
COMMENT ON COLUMN job_postings.closed_at IS '담당자 재량 마감: 넣은 뒤 고치지 않음(POSTING_CLOSE_IMMUTABLE). 마감 = least(close_at, closed_at)';

-- 마감 시각 = 둘 중 먼저 오는 쪽 (least는 NULL을 건너뜀). 둘 다 NULL = 열려 있음
CREATE FUNCTION posting_closed_at(p_posting text) RETURNS timestamptz LANGUAGE sql STABLE AS $$
  SELECT least(close_at, closed_at) FROM job_postings WHERE posting_code = p_posting
$$;
CREATE FUNCTION posting_closed(p_posting text, p_at timestamptz DEFAULT now()) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT coalesce(posting_closed_at(p_posting) <= p_at, false)
$$;
-- 링크의 실제 기한 = min(발송 때 정한 만료, 그 뒤 재량 마감)
CREATE FUNCTION invite_expiry(p_invite bigint) RETURNS timestamptz LANGUAGE sql STABLE AS $$
  SELECT least(i.expires_at, p.closed_at)
  FROM coding_invite i JOIN applications a USING (application_id) JOIN job_postings p USING (posting_code)
  WHERE i.invite_id = p_invite
$$;

CREATE FUNCTION guard_posting_close() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.closed_at IS NOT NULL AND NEW.closed_at IS DISTINCT FROM OLD.closed_at THEN
    RAISE EXCEPTION 'POSTING_CLOSE_IMMUTABLE: 공고 % 의 재량 마감은 고치거나 되돌리지 않습니다', OLD.posting_code;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER job_postings_close_guard BEFORE UPDATE OF closed_at ON job_postings
  FOR EACH ROW EXECUTE FUNCTION guard_posting_close();

-- ─── 2. 상태: 마감 뒤 응시 중에 멈춘 건 → no_show ─────────────────
INSERT INTO status_transitions VALUES
 ('coding',    'no_show', '전형 마감·재량 마감 때 코딩 중 멈춤 (장치 문제 등)'),
 ('interview', 'no_show', '전형 마감·재량 마감 때 화상 중 멈춤 (장치 문제 등)');

-- ─── 3. 장치 점검 위치 ──────────────────────────────────────
ALTER TABLE device_check ADD COLUMN phase text CHECK (phase IN ('coding','interview'));
UPDATE device_check SET phase = 'interview' WHERE phase IS NULL;
ALTER TABLE device_check ALTER COLUMN phase SET NOT NULL;
COMMENT ON COLUMN device_check.phase IS '점검한 곳 (코딩 시작 전·화상 S2 직전). 회차는 링크 단위로 합산(최대 device_tries)';

-- ─── 4. 공고 평가 완료: 마감 조건 추가 ────────────────────────
CREATE OR REPLACE FUNCTION posting_eval_complete(p_posting text) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT posting_closed(p_posting)
     AND NOT EXISTS (SELECT 1 FROM applications
                     WHERE posting_code = p_posting AND status IN ('invite_sent','coding','interview'))
$$;

DROP VIEW v_posting_eval_status;
CREATE VIEW v_posting_eval_status AS
SELECT p.posting_code, p.title, p.hrq_doc, p.headcount, p.apply_until, p.close_at, p.closed_at, p.closed_by,
       posting_closed(p.posting_code) AS closed,
       count(*) FILTER (WHERE a.status IN ('invite_sent','coding','interview')) AS in_progress,
       count(*) FILTER (WHERE a.status = 'report_ready')                    AS report_ready,
       count(*) FILTER (WHERE a.status IN ('final_pass','final_fail'))      AS decided,
       count(*) FILTER (WHERE a.status = 'no_show')                         AS no_show,
       posting_eval_complete(p.posting_code)                                AS complete,
       posting_rank_final(p.posting_code)                                   AS rank_final,
       (SELECT max(created_at) FROM llm_ranking_run r WHERE r.posting_code = p.posting_code AND r.phase = 'finalize') AS rank_finalized_at
FROM job_postings p LEFT JOIN applications a USING (posting_code)
GROUP BY p.posting_code, p.title, p.hrq_doc, p.headcount, p.apply_until, p.close_at, p.closed_at, p.closed_by;

CREATE OR REPLACE VIEW v_invite_expired AS
SELECT a.application_id, a.posting_code, i.invite_id, i.sent_at, invite_expiry(i.invite_id) AS expires_at,
       (SELECT count(*) FROM device_check d WHERE d.invite_id = i.invite_id AND NOT d.ok) AS device_failures
FROM applications a JOIN coding_invite i ON i.application_id = a.application_id AND i.revoked_at IS NULL
WHERE a.status = 'invite_sent' AND invite_expiry(i.invite_id) <= now();   -- 기한 시각부터 만료

-- 마감됐는데 응시 중 건이 남은 공고 → 스케줄러가 그 thread들을 deadline으로 재개해 no_show
CREATE VIEW v_posting_close_due AS
SELECT a.posting_code, posting_closed_at(a.posting_code) AS closed_at, a.application_id, a.status
FROM applications a
WHERE a.status IN ('invite_sent','coding','interview') AND posting_closed(a.posting_code);

-- ═══ 검사 (함수 바꿈) ═══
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

CREATE OR REPLACE FUNCTION guard_device_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ex timestamptz; rv timestamptz;
BEGIN
  IF NEW.try_no > (SELECT device_tries FROM hiring_policy) THEN
    RAISE EXCEPTION 'DEVICE_TRIES: 장치 점검은 %회까지입니다', (SELECT device_tries FROM hiring_policy);
  END IF;
  SELECT invite_expiry(invite_id), revoked_at INTO ex, rv FROM coding_invite WHERE invite_id = NEW.invite_id;
  IF rv IS NOT NULL OR NEW.checked_at >= ex THEN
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
                                          AND revoked_at IS NULL AND invite_expiry(invite_id) > now()) THEN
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
    SELECT invite_expiry(invite_id) INTO ex FROM coding_invite WHERE application_id = NEW.application_id AND revoked_at IS NULL;
    IF ex IS NULL THEN
      RAISE EXCEPTION 'STATUS_NEEDS_INVITE: 살아 있는 응시 안내가 없습니다';
    END IF;
    IF NEW.status = 'coding' AND ex <= now() THEN
      RAISE EXCEPTION 'INVITE_EXPIRED: 응시 기한(%)이 지났습니다', ex;
    END IF;
    IF NEW.status = 'no_show' AND ex > now() THEN
      RAISE EXCEPTION 'NO_SHOW_BEFORE_DEADLINE: 응시 기한(%) 전에는 불참 처리할 수 없습니다', ex;
    END IF;
  END IF;
  -- 전형 마감(마감 날짜·재량 마감) 뒤 응시 중에 멈춘 건 → no_show (0030)
  IF NEW.status = 'no_show' AND OLD.status IN ('coding', 'interview') AND NOT posting_closed(NEW.posting_code) THEN
    RAISE EXCEPTION 'NO_SHOW_POSTING_OPEN: 공고 % 이 아직 마감되지 않았습니다 (응시 중 지원 건은 마감 뒤에만 불참 처리)', NEW.posting_code;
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
