-- 0033 되돌리기. 보충 질문·확정 아님 기록이 있으면 지우지 않고 멈춘다.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM interview_turn WHERE kind = 'supp') OR EXISTS (SELECT 1 FROM interview_result WHERE provisional) THEN
    RAISE EXCEPTION 'DOWN_0033_HAS_DATA: 보충 질문 또는 확정 아님 기록이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
ALTER TABLE interview_result DROP CONSTRAINT interview_result_provisional_check;
ALTER TABLE interview_result DROP COLUMN provisional_reason;
ALTER TABLE interview_result DROP COLUMN provisional;
ALTER TABLE interview_turn DROP CONSTRAINT interview_turn_supp_check;
ALTER TABLE interview_turn DROP CONSTRAINT interview_turn_check1;
ALTER TABLE interview_turn ADD CONSTRAINT interview_turn_check1 CHECK (track = 'nontech' OR (kind = 'main' AND depth = 0)
  OR (kind = 'retry' AND depth IN (0, 1)) OR (kind = 'f1' AND depth = 1) OR (kind = 'f2' AND depth = 2));
ALTER TABLE interview_turn DROP CONSTRAINT interview_turn_kind_check;
ALTER TABLE interview_turn ADD CONSTRAINT interview_turn_kind_check CHECK (kind IN ('q1','q2','main','retry','f1','f2'));
ALTER TABLE interview_turn DROP CONSTRAINT interview_turn_supp_fkey;
ALTER TABLE interview_turn DROP COLUMN supp_of;
