-- 0037 되돌리기. 새 칸에 값이 있는 문항이 하나라도 있으면 지우지 않고 멈춘다.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM interview_turn WHERE answer_source <> 'voice' OR answer_raw IS NOT NULL OR answer_edit_ratio IS NOT NULL OR answer_input_ms IS NOT NULL) THEN
    RAISE EXCEPTION 'DOWN_0037_HAS_DATA: 인식 원본·수정률·글 답변 기록이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
DROP VIEW v_interview_answer_review;
ALTER TABLE interview_turn
  DROP CONSTRAINT interview_turn_text_cols,
  DROP CONSTRAINT interview_turn_voice_cols,
  DROP COLUMN answer_input_ms,
  DROP COLUMN answer_edit_ratio,
  DROP COLUMN answer_raw,
  DROP COLUMN answer_source;
