-- 0038 되돌리기. 계정·세션·발송 기록이 하나라도 있으면 지우지 않고 멈춘다.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM staff_accounts) OR EXISTS (SELECT 1 FROM staff_sessions) OR EXISTS (SELECT 1 FROM mail_log) THEN
    RAISE EXCEPTION 'DOWN_0038_HAS_DATA: 담당관 계정·세션 또는 메일 발송 기록이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
DROP TABLE mail_log;
DROP FUNCTION guard_mail_log();
DROP TABLE staff_sessions;
DROP TABLE staff_accounts;
