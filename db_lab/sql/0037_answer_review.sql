-- 0037 인식 글 확인·수정(E-07)과 글로 답하기(E-06) (계정주 11-13 승인: PROPOSAL_0037.md, 구현 지시 11-13)
-- 결정: E-07 = 마이크 오인식 수정용. 평가는 확정한 글(수정본), 인식 원본은 보관, 수정률 = 공백·문장부호 제외 편집 거리 ÷ 원본 길이, 수정률 높은 건은 담당관 배지만.
--       E-06 = 마이크 불량 대비용. 마이크만 3회 실패하면 글로 답하기를 바로 허용(신청·승인 없음), 글 입력은 붙여넣기 금지·입력 시간 기록.
-- 평가·CE·NLI·judge는 계속 interview_turn.answer(확정한 글)만 읽는다. 새 칸은 담당관 확인용 기록이고 점수·순위·판정에 쓰지 않는다.
-- 새 표는 없다. 점검 결과는 기존 device_check(0026, detail jsonb)에 기록한다.

ALTER TABLE interview_turn
  ADD COLUMN answer_source     text NOT NULL DEFAULT 'voice' CHECK (answer_source IN ('voice', 'text')),   -- text = 글로 답하기(마이크 불량)
  ADD COLUMN answer_raw        text,                                  -- 음성 인식 원본(개인정보). 글 답변·무응답·수정 안 한 경우도 원본을 남긴다
  ADD COLUMN answer_edit_ratio numeric(4, 3) CHECK (answer_edit_ratio BETWEEN 0 AND 1),   -- 수정률(공백·문장부호 제외 편집 거리 ÷ 원본 길이). 수정 안 했으면 0. 음성이 아니면 NULL
  ADD COLUMN answer_input_ms   integer CHECK (answer_input_ms >= 0),  -- 글 입력 시간(첫 입력~제출, ms). 글 답변만
  ADD CONSTRAINT interview_turn_voice_cols CHECK (answer_source = 'voice' OR (answer_raw IS NULL AND answer_edit_ratio IS NULL)),
  ADD CONSTRAINT interview_turn_text_cols  CHECK (answer_source = 'text'  OR answer_input_ms IS NULL);
COMMENT ON COLUMN interview_turn.answer_source IS '답변 출처(0037): voice = 음성 인식(확정한 글), text = 글로 답하기(마이크 불량). 점수·judge·순위에 쓰지 않는다';
COMMENT ON COLUMN interview_turn.answer_raw IS '음성 인식 원본(0037). 평가·CE·NLI·judge는 읽지 않는다(answer만). 담당관 확인용';
COMMENT ON COLUMN interview_turn.answer_edit_ratio IS '수정률(0037): 공백·문장부호를 뺀 글자의 편집 거리 ÷ 원본 길이. 담당관 배지에만 쓴다';
COMMENT ON COLUMN interview_turn.answer_input_ms IS '글 입력 시간 ms(0037): 글로 답하기에서 첫 입력부터 제출까지. 담당관 참고용';

-- 담당관 화면(ADM-033)용 읽기 뷰: 문항별 인식 원본·확정 글·수정률·출처. 배지(수정률 높음·글로 답함)는 코드가 설정값으로 정한다(기준값은 DB가 아니라 settings).
CREATE VIEW v_interview_answer_review AS
SELECT s.application_id, t.item, t.kind, t.answer_status, t.answer_source, t.answer_raw, t.answer AS answer_confirmed, t.answer_edit_ratio, t.answer_input_ms
FROM interview_turn t JOIN interview_session s USING (session_id);
COMMENT ON VIEW v_interview_answer_review IS '문항별 답변 확인용(0037). 읽기 전용 표시이며 점수·judge·순위에 쓰지 않는다.';
