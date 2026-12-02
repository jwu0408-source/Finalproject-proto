-- 0038 담당관 로그인(E-02)과 메일 발송 기록(E-12) (계정주 11-14 결정, 구현 지시 11-14: PROPOSAL_0038.md)
-- 결정: 담당관 = 회사 내부 아이디·비밀번호, 로그인 이메일이 …@….com 형태면 로그인. 2단계 인증·가입 승인 없음. 알림은 메일로 발송.
-- 제안서 질문 5개는 권장안으로 진행(허용 도메인은 설정값, 계정은 관리 명령, 메일 종류는 응시 안내+불합격·보류·불참 안내, SMTP 미정이면 파일 발신함, mail_log 포함).

-- (1) 담당관 계정: 비밀번호는 scrypt 해시만. 퇴사 등은 active=false 로 로그인만 막고 기록은 둔다.
CREATE TABLE staff_accounts (
  staff_id      bigserial PRIMARY KEY,
  login_email   text NOT NULL CHECK (login_email ~* '^[^@\s]+@[^@\s]+\.com$'),
  password_hash text NOT NULL,
  display_name  text NOT NULL CHECK (btrim(display_name) <> ''),
  active        boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz
);
CREATE UNIQUE INDEX staff_accounts_email_uq ON staff_accounts (lower(login_email));
COMMENT ON TABLE staff_accounts IS '담당관(관리자) 계정 (0038). 결정자 기록(decided_by 등)에는 login_email 이 들어간다. 지원자 계정(applicant_accounts)과 표·쿠키를 나눈다.';

CREATE TABLE staff_sessions (
  token_hash text PRIMARY KEY,                                   -- 세션 토큰은 sha256 해시만 저장(원문은 쿠키에만)
  staff_id   bigint NOT NULL REFERENCES staff_accounts (staff_id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
CREATE INDEX staff_sessions_staff_idx ON staff_sessions (staff_id);

-- (2) 메일 발송 기록: 시도마다 한 줄(쌓기만). 수신 주소는 가려서(앞 글자만) 남기고, 본문·링크·토큰은 남기지 않는다.
CREATE TABLE mail_log (
  mail_id        bigserial PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES applications (application_id) ON DELETE CASCADE,
  kind           text NOT NULL CHECK (kind IN ('invite', 'reject', 'hold', 'no_show')),
  status         text NOT NULL CHECK (status IN ('sent', 'outbox', 'failed')),   -- outbox = 파일 발신함에만 저장(실제 발송 아님)
  backend        text NOT NULL CHECK (backend IN ('smtp', 'file')),
  to_masked      text NOT NULL,
  error          text,
  sent_by        text NOT NULL CHECK (btrim(sent_by) <> ''),
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK ((status = 'failed') = (error IS NOT NULL))
);
CREATE INDEX mail_log_application_idx ON mail_log (application_id, created_at);
CREATE FUNCTION guard_mail_log() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'MAIL_LOG_APPEND_ONLY: 메일 발송 기록은 고치거나 지우지 않습니다';
END $$;
CREATE TRIGGER mail_log_append_only BEFORE UPDATE OR DELETE ON mail_log FOR EACH ROW EXECUTE FUNCTION guard_mail_log();
COMMENT ON TABLE mail_log IS '메일 발송 시도 기록 (0038, 쌓기만). 본문·링크·토큰·전체 주소는 남기지 않는다. 상태·점수·판정과 무관하다.';
