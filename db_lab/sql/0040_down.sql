-- 0040 되돌리기: 구글 연결·비밀번호/휴대폰이 없는 계정이 있으면 멈춘다(데이터 보존).
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM applicant_social_identities) THEN
    RAISE EXCEPTION '0040_down: 구글 연결 행이 있어 되돌릴 수 없습니다';
  END IF;
  IF EXISTS (SELECT 1 FROM applicant_accounts WHERE password_hash IS NULL OR phone IS NULL) THEN
    RAISE EXCEPTION '0040_down: 비밀번호나 휴대폰이 없는 계정이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
DROP TABLE applicant_social_identities;
ALTER TABLE applicant_accounts ALTER COLUMN phone SET NOT NULL;
ALTER TABLE applicant_accounts ALTER COLUMN password_hash SET NOT NULL;
COMMENT ON COLUMN applicant_accounts.password_hash IS NULL;
COMMENT ON COLUMN applicant_accounts.phone IS NULL;
