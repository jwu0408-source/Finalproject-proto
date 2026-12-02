-- 0034 지원자 계정·지원서 수정·문의·동의 기록 (E-01, 계정주 2026-11-13 승인: PROPOSAL_0034.md 개정 2판)
-- 결정: D1 = 같은 공고만 막기(새 정책 없음 — 계정이 후보를 한 사람으로 묶으면 기존 UNIQUE(candidate_id, posting_code)가 같은 공고 중복을 막는다),
--       0034 = 지원자 계정·지원서(E-01) + 문의·동의 기록(같이 승인), 0035 = 응시 기간.
-- 비밀번호는 해시만(scrypt, 앱에서), 세션 토큰은 해시만 저장한다. 평문은 어디에도 없다.

-- ─── 1. 지원자 계정 (CAN-002~004) ───────────────────────────────
CREATE TABLE applicant_accounts (
  account_id           bigserial PRIMARY KEY,
  email                text NOT NULL CHECK (btrim(email) <> '' AND position('@' IN email) > 1),
  password_hash        text NOT NULL CHECK (btrim(password_hash) <> ''),
  name                 text NOT NULL CHECK (btrim(name) <> ''),
  phone                text NOT NULL CHECK (btrim(phone) <> ''),
  candidate_id         bigint UNIQUE REFERENCES candidates (candidate_id),    -- 첫 지원 때 연결, 이후 같은 후보를 재사용
  created_at           timestamptz NOT NULL DEFAULT now(),
  withdrawn_at         timestamptz,
  rejoin_blocked_until timestamptz,                                           -- 탈퇴 뒤 재가입 제한. 규칙은 OPEN-D4(철회 기준)가 정해질 때까지 NULL
  CHECK (rejoin_blocked_until IS NULL OR withdrawn_at IS NOT NULL)
);
CREATE UNIQUE INDEX applicant_accounts_email_uq ON applicant_accounts (lower(email));
COMMENT ON TABLE applicant_accounts IS '지원자 계정 (0034, E-01). 평문 비밀번호 없음. 후보(candidates)와 1:1로 묶어 같은 공고 중복 지원을 막는다 (D1-A)';
COMMENT ON COLUMN applicant_accounts.candidate_id IS '첫 지원 때 연결. 이후 지원은 같은 후보를 재사용 → UNIQUE(candidate_id, posting_code)';

CREATE TABLE applicant_sessions (
  token_hash text PRIMARY KEY CHECK (btrim(token_hash) <> ''),               -- 토큰 해시만 (쿠키 HttpOnly·SameSite=Lax)
  account_id bigint NOT NULL REFERENCES applicant_accounts (account_id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  CHECK (expires_at > created_at)
);
CREATE INDEX applicant_sessions_account_idx ON applicant_sessions (account_id);
CREATE INDEX applicant_sessions_expires_idx ON applicant_sessions (expires_at);
COMMENT ON TABLE applicant_sessions IS '지원자 로그인 세션 (0034). 토큰 원문은 저장하지 않는다';

-- ─── 2. 지원서 수정 (CAN-005: 접수 마감 전까지만) ─────────────────
-- 수정 가능 = 지원 건이 'submitted'이고, 공고 지원 마감(apply_until)이 없거나 아직 지나지 않았고, 1차 평가가 아직 시작되지 않음.
-- (resumes는 지원 건 단위라 다른 공고의 지원서에는 영향이 없다. 같은 공고 안에서 평가 근거·인용이 바뀐 글을 가리키지 않게 평가 시작 뒤에는 닫는다.)
-- 마감 시점 저장본이 제출본이다.
ALTER TABLE resumes ADD COLUMN updated_at timestamptz;
COMMENT ON COLUMN resumes.updated_at IS '지원자가 지원서를 고친 시각 (0034). 이 칸을 바꾸는 갱신만 마감 검사(RESUME_EDIT_CLOSED)를 받는다 — 시스템의 적재·요약 갱신은 이 칸을 건드리지 않는다';

CREATE FUNCTION resume_editable(p_application bigint, p_at timestamptz DEFAULT now()) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT coalesce((SELECT a.status = 'submitted' AND (p.apply_until IS NULL OR p_at <= p.apply_until)
                          AND NOT EXISTS (SELECT 1 FROM screening_evaluations e WHERE e.application_id = a.application_id)
                   FROM applications a JOIN job_postings p USING (posting_code) WHERE a.application_id = p_application), false)
$$;

-- 지원서 수정 경로는 먼저 resumes.updated_at 을 갱신(이 검사를 통과)한 같은 트랜잭션에서 내용을 바꾼다.
CREATE FUNCTION guard_resume_edit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT resume_editable(NEW.application_id) THEN                            -- UPDATE OF updated_at 에서만 불린다(이 칸을 갱신 목록에 넣은 수정만 검사)
    RAISE EXCEPTION 'RESUME_EDIT_CLOSED: 지원 건 % 의 지원서는 접수 마감 뒤에는 고칠 수 없습니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER resumes_edit_guard BEFORE UPDATE OF updated_at ON resumes FOR EACH ROW EXECUTE FUNCTION guard_resume_edit();

-- 내용 보호: 지원자 수정 경로는 트랜잭션 안에서 SET LOCAL interview.actor = 'applicant' 를 켠다. 그 값이 켜진 변경만 resumes·resume_* 에서 마감·평가 시작 여부를 검사한다.
-- 시스템의 적재·요약·재색인은 이 값을 켜지 않으므로 마감 뒤에도 그대로 돈다(INSERT 적재 포함).
CREATE FUNCTION guard_resume_actor() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE j jsonb; app bigint;
BEGIN
  IF coalesce(current_setting('interview.actor', true), '') = 'applicant' THEN
    j := to_jsonb(CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END);
    app := (j ->> 'application_id')::bigint;
    IF app IS NULL AND j ? 'resume_id' THEN
      SELECT application_id INTO app FROM resumes WHERE resume_id = (j ->> 'resume_id')::bigint;
    ELSIF app IS NULL AND j ? 'resume_skill_id' THEN
      SELECT r.application_id INTO app FROM resume_skills s JOIN resumes r USING (resume_id) WHERE s.resume_skill_id = (j ->> 'resume_skill_id')::bigint;
    END IF;
    IF NOT resume_editable(app) THEN
      RAISE EXCEPTION 'RESUME_EDIT_CLOSED: 지원 건 % 의 지원서는 접수 마감 또는 1차 평가 시작 뒤에는 고칠 수 없습니다', app;
    END IF;
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['resumes', 'resume_educations', 'resume_awards', 'resume_careers', 'resume_certs', 'resume_trainings',
                           'resume_skills', 'resume_skill_items', 'resume_projects', 'resume_essays', 'resume_text_units'] LOOP
    EXECUTE format('CREATE TRIGGER %I BEFORE INSERT OR UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION guard_resume_actor()', t || '_actor_guard', t);
  END LOOP;
END $$;

-- ─── 3. 문의하기 (장치 점검 실패·응시 완료 화면; 접수된 문의는 회사가 처리한다) ──────
CREATE TABLE inquiries (
  inquiry_id     bigserial PRIMARY KEY,
  application_id bigint REFERENCES applications (application_id),
  kind           text NOT NULL CHECK (kind IN ('device', 'system', 'other')),
  body           text NOT NULL CHECK (btrim(body) <> ''),
  created_at     timestamptz NOT NULL DEFAULT now(),
  answered_by    text,
  answered_at    timestamptz,
  CHECK ((answered_by IS NULL) = (answered_at IS NULL))
);
CREATE INDEX inquiries_application_idx ON inquiries (application_id);
COMMENT ON TABLE inquiries IS '지원자 문의 (0034). 끊긴 응시 건은 문의·회사 연락으로 회사가 처리한다(D3). 시스템에는 담당관 승인 단계가 없다';

-- ─── 4. 동의 기록 (장치 점검·동의 화면) ───────────────────────────
CREATE TABLE applicant_consents (
  application_id bigint NOT NULL REFERENCES applications (application_id),
  kind           text NOT NULL CHECK (kind IN ('privacy', 'overseas', 'audio', 'ai_eval', 'face_match', 'affect')),
  agreed         boolean NOT NULL,
  at             timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (application_id, kind)
);
COMMENT ON TABLE applicant_consents IS '어떤 동의를 언제 했는지 기록·화면용 (0034). 같은 키로 덮어써 갱신한다. 동작을 가르는 판단(외부 전송 허용·표정 분석)은 세션 스냅샷 칸(interview_session.consent_api, interview_affect_run.consent)만 읽는다 — 세션 시작 때 이 표에서 한 번 복사한다 (계정주 11-13 읽는 곳 하나)';
