-- 0040: 구글 가입·로그인 (계정주 11-15 승인). 구글 전용 계정은 비밀번호가 없고, 휴대폰은 가입 직후 화면에서 받는다.
-- 토큰·프로필 사진 등 구글이 준 값은 저장하지 않는다. 구글 사용자 고유 ID(sub)만 저장해 계정을 찾는다(이메일은 바뀔 수 있어 열쇠로 쓰지 않음).
ALTER TABLE applicant_accounts ALTER COLUMN password_hash DROP NOT NULL;
ALTER TABLE applicant_accounts ALTER COLUMN phone DROP NOT NULL;      -- 기존 CHECK(빈 글 금지)는 그대로 — NULL 은 '아직 입력 안 함'

CREATE TABLE applicant_social_identities (
  account_id       bigint      NOT NULL REFERENCES applicant_accounts(account_id) ON DELETE CASCADE,
  provider         text        NOT NULL CHECK (provider IN ('google')),
  provider_subject text        NOT NULL CHECK (btrim(provider_subject) <> ''),
  created_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (account_id, provider),                                  -- 한 계정에 제공사별 하나
  UNIQUE (provider, provider_subject)                                  -- 같은 구글 계정은 한 지원자 계정에만
);
COMMENT ON TABLE applicant_social_identities IS '간편 가입·로그인 연결(구글). 고유 ID만 저장, 토큰·프로필 없음. 탈퇴하면 코드가 이 행을 지운다.';
COMMENT ON COLUMN applicant_accounts.password_hash IS 'scrypt 해시. NULL = 구글 전용 계정(비밀번호 로그인 불가)';
COMMENT ON COLUMN applicant_accounts.phone IS 'NULL = 구글 가입 뒤 아직 입력 전(입력 전에는 지원 불가, 코드가 막음)';
