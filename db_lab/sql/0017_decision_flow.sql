-- 11-08 이력서 세션 요청 「1차 실험 결과 공유 + 다음 흐름 준비」 2·1, 계정주 14:24·14:26 방향, 계정주 선택(14:4x)
--   사람 불합격 = 새 값 screen_rejected / 보류 = submitted 그대로 + 결정 기록 / opinion = jsonb + 화면용 뷰 / 지금 만들고 a~d는 나중에
-- 판단 = 사람, DB 쓰기·상태 바꾸기 = 코드, 글 = LLM. DB는 허용 전이만 받는다.
-- 정할 것(a 코딩→화상 간격, b 코딩 여는 방식, c 불참·취소, d 불합격자 보관)은 이 판에 넣지 않음.

-- ─── 1. 상태 값 ──────────────────────────────────────────────
ALTER TABLE applications DROP CONSTRAINT applications_status_check;
ALTER TABLE applications ADD CONSTRAINT applications_status_check CHECK (status IN (
  'submitted', 'screen_failed', 'screen_rejected', 'screen_passed', 'coding_waiting', 'scheduled',
  'coding', 'interview', 'final_pass', 'final_fail', 'withdrawn'));

-- 허용 전이 (여기 없는 전이는 트리거가 거부)
CREATE TABLE status_transitions (
  from_status text NOT NULL,
  to_status   text NOT NULL,
  note        text NOT NULL,
  PRIMARY KEY (from_status, to_status)
);
INSERT INTO status_transitions VALUES
 ('submitted',      'screen_failed',   '하드 필터 탈락 (screen.py, SQL)'),
 ('submitted',      'screen_passed',   '담당관 합격 결정 (최근 결정 = pass)'),
 ('submitted',      'screen_rejected', '담당관 불합격 결정 (최근 결정 = reject)'),
 ('screen_passed',  'coding_waiting',  '합격 후 단계(입사후포부·성격 요약, HyDE) 끝'),
 ('coding_waiting', 'scheduled',       '코딩 테스트 일정 입력됨'),
 ('scheduled',      'coding_waiting',  '일정 취소 (일정 행이 없어야 함)'),
 ('scheduled',      'coding',          '그날 코딩 테스트 시작'),
 ('coding',         'interview',       '코딩 끝 → 화상 면접'),
 ('interview',      'final_pass',      '최종 합격'),
 ('interview',      'final_fail',      '최종 불합격');
INSERT INTO status_transitions
SELECT s, 'withdrawn', '지원 철회'
FROM unnest('{submitted,screen_passed,coding_waiting,scheduled,coding,interview}'::text[]) s;

-- ─── 2. 담당관 결정 기록 (AI 결론과 따로, 고치지 않고 쌓기만) ──
CREATE TABLE screening_decisions (
  decision_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
  decision       text NOT NULL CHECK (decision IN ('pass', 'reject', 'hold')),
  decided_by     text NOT NULL CHECK (btrim(decided_by) <> ''),
  decided_at     timestamptz NOT NULL DEFAULT now(),
  evaluation_id  bigint REFERENCES screening_evaluations(evaluation_id),   -- 참고한 AI 평가 (없을 수 있음)
  reason         text
);
CREATE INDEX screening_decisions_app ON screening_decisions (application_id, decided_at DESC, decision_id DESC);

CREATE FUNCTION guard_screening_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'DECISION_APPEND_ONLY: 결정 기록은 고치거나 지우지 않습니다 (새 결정을 넣으세요)';
  END IF;
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st <> 'submitted' THEN
    RAISE EXCEPTION 'DECISION_WRONG_STATUS: application % 상태 % 에는 1차 결정을 넣을 수 없습니다', NEW.application_id, st;
  END IF;
  IF NEW.evaluation_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM screening_evaluations WHERE evaluation_id = NEW.evaluation_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_OTHER_EVALUATION: 평가 % 은 application % 의 것이 아닙니다', NEW.evaluation_id, NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER screening_decisions_guard BEFORE INSERT OR UPDATE OR DELETE ON screening_decisions
  FOR EACH ROW EXECUTE FUNCTION guard_screening_decision();

CREATE VIEW v_latest_decision AS
SELECT DISTINCT ON (application_id) application_id, decision_id, decision, decided_by, decided_at, evaluation_id, reason
FROM screening_decisions
ORDER BY application_id, decided_at DESC, decision_id DESC;

-- ─── 3. 일정 (지원 건 × 종류 하나, 바뀔 때마다 이력) ─────────
CREATE TABLE schedules (
  application_id bigint NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
  kind           text NOT NULL CHECK (kind IN ('coding', 'video')),
  starts_at      timestamptz NOT NULL,
  entered_by     text NOT NULL CHECK (btrim(entered_by) <> ''),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (application_id, kind)
);
CREATE TABLE schedule_changes (
  change_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
  kind           text NOT NULL,
  action         text NOT NULL CHECK (action IN ('set', 'change', 'cancel')),
  old_starts_at  timestamptz,
  new_starts_at  timestamptz,
  changed_by     text NOT NULL,
  changed_at     timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION guard_schedule() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text; app bigint := coalesce(NEW.application_id, OLD.application_id);
BEGIN
  SELECT status INTO st FROM applications WHERE application_id = app;
  IF TG_OP <> 'DELETE' AND st NOT IN ('coding_waiting', 'scheduled') THEN
    RAISE EXCEPTION 'SCHEDULE_WRONG_STATUS: application % 상태 % 에는 일정을 넣을 수 없습니다', app, st;
  END IF;
  IF TG_OP = 'INSERT' THEN
    INSERT INTO schedule_changes (application_id, kind, action, new_starts_at, changed_by)
    VALUES (NEW.application_id, NEW.kind, 'set', NEW.starts_at, NEW.entered_by);
  ELSIF TG_OP = 'UPDATE' THEN
    IF NEW.application_id <> OLD.application_id OR NEW.kind <> OLD.kind THEN
      RAISE EXCEPTION 'SCHEDULE_KEY_CHANGE: 지원 건·종류는 바꾸지 않습니다';
    END IF;
    NEW.updated_at := now();
    INSERT INTO schedule_changes (application_id, kind, action, old_starts_at, new_starts_at, changed_by)
    VALUES (NEW.application_id, NEW.kind, 'change', OLD.starts_at, NEW.starts_at, NEW.entered_by);
  ELSE
    -- 지울 때는 누가 지웠는지 세션 설정으로 받는다: SET LOCAL app.actor = '<담당관>'
    INSERT INTO schedule_changes (application_id, kind, action, old_starts_at, changed_by)
    VALUES (OLD.application_id, OLD.kind, 'cancel', OLD.starts_at,
            coalesce(nullif(current_setting('app.actor', true), ''), 'unknown'));
    RETURN OLD;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER schedules_guard BEFORE INSERT OR UPDATE OR DELETE ON schedules
  FOR EACH ROW EXECUTE FUNCTION guard_schedule();

-- ─── 4. 상태 전이 트리거 ─────────────────────────────────────
CREATE FUNCTION guard_status_transition() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER applications_status_transition BEFORE UPDATE OF status ON applications
  FOR EACH ROW EXECUTE FUNCTION guard_status_transition();

-- 처음 넣을 때는 submitted만 (다른 상태로 바로 넣으면 결정·전이 검사를 건너뜀)
CREATE FUNCTION guard_application_insert() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status <> 'submitted' THEN
    RAISE EXCEPTION 'STATUS_INSERT: 새 지원 건은 submitted로만 넣습니다 (지금 %)', NEW.status;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER applications_insert_status BEFORE INSERT ON applications
  FOR EACH ROW EXECUTE FUNCTION guard_application_insert();

-- ─── 5. 합격 후 단계 가드를 결정 기록과 연결 ──────────────────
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

-- ─── 6. 화면용 뷰 (opinion jsonb 그대로, 키를 칸으로 펼침) ────
CREATE VIEW v_screening_display AS
SELECT e.evaluation_id, e.application_id, a.posting_code, a.status,
       e.conclusion, e.conclusion_reason,
       e.opinion -> 'strength_summary'    AS strength_summary,
       e.opinion -> 'conclusion_evidence' AS conclusion_evidence,
       e.opinion -> 'conclusion_llm'      AS conclusion_llm,
       e.opinion -> 'project_fit'         AS project_fit,
       e.opinion -> 'award_cert_opinion'  AS award_cert_opinion,
       e.verify_status, e.prompt_version, e.llm_model, e.created_at,
       d.decision AS latest_decision, d.decided_by, d.decided_at
FROM screening_evaluations e
JOIN applications a USING (application_id)
LEFT JOIN v_latest_decision d USING (application_id);
