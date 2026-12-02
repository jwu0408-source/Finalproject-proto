-- 0035 응시 기간(α안)·마지막 시작 시각·공고 출처·코딩 오류 기록 (계정주 결정 11-13)
-- 결정: 1차 통과자는 공고마다 정해진 응시 기간 안에서만 코딩·화상을 본다.
--  · 구조: exam_until 은 만들지 않는다. close_at(전형 마감)이 기간 끝, exam_from(새 칸)이 기간 시작.
--  · exam_from 이 있는 공고: 지원 건 기한 = min(close_at, 재량 마감). invite_days(7일)는 쓰지 않는다.
--  · exam_from 이 없는 공고: 지금 규칙 그대로 min(발송 + invite_days, close_at, 재량 마감).
--  · 응시 시작은 링크가 유효하고 now ≥ exam_from 일 때만. 안내는 기간 전에 보내도 된다.
--  · 마지막 시작 시각 = 기한 − expected_minutes(150, 잠정), 지원 건별 계산값(함수, 저장하지 않음).
--  · 기간이 끝나면 no_show(D3, 기존 v_posting_close_due·v_invite_expired 그대로). 연장은 close_at 만, exam_window_log 에 기록.
-- 같이 넣는 것(승인 11-13): job_postings.source(공고 출처), hiring_policy.expected_minutes(잠정 표시), coding_session.error_at·error_note.

-- ─── 1. 공고: 응시 시작(exam_from)·출처(source) ──────────────────
ALTER TABLE job_postings ADD COLUMN exam_from timestamptz;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_exam_from
  CHECK (exam_from IS NULL OR (close_at IS NOT NULL AND exam_from < close_at));           -- 기간이 있는 공고는 끝(close_at)이 반드시 있다
COMMENT ON COLUMN job_postings.exam_from IS '응시 기간 시작 (0035). 있으면 지원 건 기한 = min(close_at, 재량 마감)이고 발송 + invite_days 는 쓰지 않는다. 링크는 now ≥ exam_from 일 때만 시작할 수 있다';
ALTER TABLE job_postings ADD COLUMN source text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'doc_agent'));
COMMENT ON COLUMN job_postings.source IS '공고를 만든 경로 (0035). create_posting() 한 함수만 쓴다: manual = 관리자 화면, doc_agent = 문서 편입 에이전트';

-- ─── 2. 연장은 close_at 만, 기록을 남긴다 ─────────────────────────
CREATE TABLE exam_window_log (
  log_id        bigserial PRIMARY KEY,
  posting_code  text NOT NULL REFERENCES job_postings (posting_code),
  old_close_at  timestamptz NOT NULL,
  new_close_at  timestamptz NOT NULL CHECK (new_close_at > old_close_at),                -- 연장만
  changed_by    text NOT NULL CHECK (btrim(changed_by) <> ''),
  reason        text NOT NULL CHECK (btrim(reason) <> ''),
  at            timestamptz NOT NULL DEFAULT now(),
  txid          bigint NOT NULL DEFAULT txid_current()                                   -- close_at 변경과 같은 트랜잭션에서 쓴 기록인지 확인
);
CREATE INDEX exam_window_log_posting_idx ON exam_window_log (posting_code, at);
COMMENT ON TABLE exam_window_log IS '응시 기간 끝(close_at) 연장 기록 (0035, append-only). 단축·삭제는 없다';

CREATE FUNCTION guard_exam_window_log() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'EXAM_WINDOW_LOG_APPEND_ONLY: 연장 기록은 고치거나 지우지 않습니다';
END $$;
CREATE TRIGGER exam_window_log_append_only BEFORE UPDATE OR DELETE ON exam_window_log FOR EACH ROW EXECUTE FUNCTION guard_exam_window_log();

-- close_at 이 한번 정해진 뒤에는 늘리는 것만 허용하고, 같은 트랜잭션의 연장 기록이 있어야 한다. 마감(재량 마감·전형 마감 경과) 뒤에는 연장할 수 없다.
-- exam_from 은 이 공고로 응시 안내가 한 건이라도 나간 뒤에는 고치지 않는다(이미 받은 링크의 시작 시각이 바뀌지 않게).
CREATE FUNCTION guard_exam_window() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.close_at IS DISTINCT FROM OLD.close_at AND OLD.close_at IS NOT NULL THEN
    IF NEW.close_at IS NULL OR NEW.close_at <= OLD.close_at THEN
      RAISE EXCEPTION 'EXAM_WINDOW_EXTEND_ONLY: 공고 % 의 전형 마감(응시 기간 끝)은 늘리는 것만 허용합니다', OLD.posting_code;
    END IF;
    IF posting_closed(OLD.posting_code) THEN
      RAISE EXCEPTION 'EXAM_WINDOW_CLOSED: 공고 % 는 이미 마감되어 연장할 수 없습니다', OLD.posting_code;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM exam_window_log WHERE posting_code = OLD.posting_code AND old_close_at = OLD.close_at
                   AND new_close_at = NEW.close_at AND txid = txid_current()) THEN
      RAISE EXCEPTION 'EXAM_WINDOW_LOG_REQUIRED: 공고 % 의 연장은 같은 트랜잭션에 연장 기록(exam_window_log)이 있어야 합니다', OLD.posting_code;
    END IF;
  END IF;
  IF NEW.exam_from IS DISTINCT FROM OLD.exam_from AND OLD.exam_from IS NOT NULL
     AND EXISTS (SELECT 1 FROM coding_invite i JOIN applications a USING (application_id) WHERE a.posting_code = OLD.posting_code) THEN
    RAISE EXCEPTION 'EXAM_FROM_LOCKED: 공고 % 는 응시 안내가 나간 뒤에는 응시 시작 시각을 고칠 수 없습니다', OLD.posting_code;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER job_postings_exam_window_guard BEFORE UPDATE OF close_at, exam_from ON job_postings FOR EACH ROW EXECUTE FUNCTION guard_exam_window();

-- 연장 도우미: 기록과 변경을 한 트랜잭션에서 순서대로 한다.
CREATE FUNCTION extend_close_at(p_posting text, p_new timestamptz, p_by text, p_reason text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE old_c timestamptz;
BEGIN
  SELECT close_at INTO old_c FROM job_postings WHERE posting_code = p_posting FOR UPDATE;
  IF old_c IS NULL THEN
    RAISE EXCEPTION 'EXAM_WINDOW_NO_CLOSE_AT: 공고 % 에는 연장할 전형 마감이 없습니다', p_posting;
  END IF;
  INSERT INTO exam_window_log (posting_code, old_close_at, new_close_at, changed_by, reason) VALUES (p_posting, old_c, p_new, p_by, p_reason);
  UPDATE job_postings SET close_at = p_new WHERE posting_code = p_posting;
END $$;

-- ─── 3. 예상 소요 시간 (hiring_policy 설정값, 잠정) ───────────────
ALTER TABLE hiring_policy ADD COLUMN expected_minutes smallint NOT NULL DEFAULT 150 CHECK (expected_minutes > 0);
ALTER TABLE hiring_policy ADD COLUMN expected_minutes_note text NOT NULL DEFAULT '잠정값: 코딩 시험 시간 확인 필요';
COMMENT ON COLUMN hiring_policy.expected_minutes IS '마지막 시작 시각 계산용 예상 소요(코딩 + 화상, 분). 잠정 150 (0035). 확정되면 값과 expected_minutes_note 를 바꾼다';

-- ─── 4. 코딩 중 서버 오류 기록 (화면의 "시스템 장애로 중단" 표시용, 상태·점수에 영향 없음) ──
ALTER TABLE coding_session ADD COLUMN error_at timestamptz;
ALTER TABLE coding_session ADD COLUMN error_note text;
ALTER TABLE coding_session ADD CONSTRAINT coding_session_error_pair CHECK ((error_at IS NULL) = (error_note IS NULL));
COMMENT ON COLUMN coding_session.error_at IS '코딩 중 서버 오류로 끊긴 시각 (0035). 담당관 화면 표시용, 상태 전이·점수와 무관';

-- ─── 5. 응시 기한 = 지원 건별 계산값 ─────────────────────────────
-- 기간이 있는 공고(exam_from): min(close_at, 재량 마감). 없으면 지금 규칙: 링크 만료(발송 + invite_days, close_at 상한)와 재량 마감 중 먼저.
CREATE OR REPLACE FUNCTION invite_expiry(p_invite bigint) RETURNS timestamptz LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN p.exam_from IS NOT NULL THEN least(p.close_at, p.closed_at)
              ELSE least(i.expires_at, p.closed_at) END
  FROM coding_invite i JOIN applications a USING (application_id) JOIN job_postings p USING (posting_code)
  WHERE i.invite_id = p_invite
$$;

-- 발송 때 만료: 기간이 있는 공고는 7일을 쓰지 않는다(= 전형 마감·재량 마감 중 먼저). 나머지 검사는 0030 그대로.
CREATE OR REPLACE FUNCTION guard_coding_invite() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text; v_posting text; v_from timestamptz;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT a.status, a.posting_code INTO st, v_posting FROM applications a WHERE a.application_id = NEW.application_id;
    IF st NOT IN ('coding_waiting', 'invite_sent') THEN
      RAISE EXCEPTION 'INVITE_WRONG_STATUS: application % 상태 % 에서는 응시 안내를 보낼 수 없습니다', NEW.application_id, st;
    END IF;
    IF posting_closed(v_posting, NEW.sent_at) THEN
      RAISE EXCEPTION 'INVITE_POSTING_CLOSED: application % 의 공고가 이미 마감되었습니다', NEW.application_id;
    END IF;
    SELECT exam_from INTO v_from FROM job_postings WHERE posting_code = v_posting;
    IF v_from IS NOT NULL THEN
      NEW.expires_at := posting_closed_at(v_posting);                                   -- 응시 기간이 있는 공고: 발송 + 7일을 쓰지 않는다 (0035)
    ELSE
      NEW.expires_at := least(NEW.sent_at + make_interval(days => (SELECT invite_days FROM hiring_policy)), posting_closed_at(v_posting));   -- 0030
    END IF;
  ELSIF NEW.expires_at IS DISTINCT FROM OLD.expires_at OR NEW.sent_at IS DISTINCT FROM OLD.sent_at
        OR NEW.token_hash IS DISTINCT FROM OLD.token_hash OR NEW.application_id IS DISTINCT FROM OLD.application_id THEN
    RAISE EXCEPTION 'INVITE_IMMUTABLE: 발송 시각·만료·토큰은 고치지 않습니다 (used_at·revoked_at만)';
  END IF;
  RETURN NEW;
END $$;

-- 마지막 시작 시각 = 기한 − expected_minutes (지원 건별 계산값, 저장하지 않는다)
CREATE FUNCTION exam_last_start_at(p_invite bigint) RETURNS timestamptz LANGUAGE sql STABLE AS $$
  SELECT invite_expiry(p_invite) - make_interval(mins => (SELECT expected_minutes FROM hiring_policy WHERE id = 1))
$$;

-- 응시를 시작할 수 있는가: ok | not_yet(기간 시작 전) | too_late(마지막 시작 시각 뒤) | expired(기한 지남) | revoked.
-- 시작 전(not_yet)은 링크를 사용 처리하지 않는다(호출한 쪽이 used_at 을 건드리지 않는다).
CREATE FUNCTION exam_start_state(p_invite bigint, p_at timestamptz DEFAULT now()) RETURNS text LANGUAGE sql STABLE AS $$
  SELECT CASE
           WHEN i.revoked_at IS NOT NULL THEN 'revoked'
           WHEN p_at >= invite_expiry(i.invite_id) THEN 'expired'
           WHEN p_at > exam_last_start_at(i.invite_id) THEN 'too_late'
           WHEN p.exam_from IS NOT NULL AND p_at < p.exam_from THEN 'not_yet'
           ELSE 'ok' END
  FROM coding_invite i JOIN applications a USING (application_id) JOIN job_postings p USING (posting_code)
  WHERE i.invite_id = p_invite
$$;

-- ─── 6. 담당관 화면 "시스템 장애로 중단" 표시 (읽기 전용) ────────────
-- 화상: interview_session.status = 'error'(코드가 서버 오류 때 기록), 코딩: coding_session.error_at.
CREATE VIEW v_exam_system_failure AS
SELECT a.application_id, a.posting_code, 'interview'::text AS phase, s.started_at AS at, 'interview_session.status=error'::text AS note
FROM interview_session s JOIN applications a USING (application_id) WHERE s.status = 'error'
UNION ALL
SELECT a.application_id, a.posting_code, 'coding'::text, c.error_at, c.error_note
FROM coding_session c JOIN applications a USING (application_id) WHERE c.error_at IS NOT NULL;
COMMENT ON VIEW v_exam_system_failure IS '서버 오류로 끊긴 응시 건 (0035). 담당관 화면에 "시스템 장애로 중단" 표시만 한다 — 상태 전이·점수·순위에 영향 없음(D3)';

-- ─── 7. 기간 끝 처리: 응시 중인 세션은 불참으로 바꾸지 않는다 (계정주 11-13 추가) ─────────
-- v_posting_close_due 에 last_activity_at(진행 중인 세션의 최근 활동 시각)을 더한다. 끝나지 않은 세션만 계산한다:
--   상태 coding = coding_session.ended_at 이 비어 있는 세션(세션 시작·최근 제출·문제 배정 시각 중 최근), 상태 interview = interview_session.status='running'(세션 시작·최근 문항 시각 중 최근).
-- 끝난 세션·시작 안 한 건은 NULL. 스케줄러(batch/jobs.py)가 "최근 활동이 settings exam.active_grace_minutes 안이면 이번엔 제외"한다.
-- 세션이 끝나거나 끊긴(활동 없는) 뒤에는 그대로 불참 대상(D3). 활동 판단 값은 DB가 아니라 설정에 둔다.
CREATE OR REPLACE VIEW v_posting_close_due AS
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

