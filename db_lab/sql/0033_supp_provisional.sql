-- 0033 보충 질문(supp)과 '확정 아님' (OPEN-C2, 계정주 2026-11-12 "진행 해줘")
-- RAG TRD 평가 실패 처리(1109r): 평가 실패 → 점수 4칸만 재평가 → 그래도 실패면 보충 질문(10문항에 세지 않음, 원래 문항의 주제·근거·난이도·깊이를
-- 이어받음) → 처음 답 + 보충 답으로 원래 문항 평가 → 그래도 실패면 '미평가'(0점) + 기술 점수에 '확정 아님'. S3가 보류하고 사람이 확인한다.
-- 저장: interview_turn.kind = 'supp' + supp_of(원래 문항 item), interview_result.provisional + 사유.

ALTER TABLE interview_turn ADD COLUMN supp_of smallint;
ALTER TABLE interview_turn ADD CONSTRAINT interview_turn_supp_fkey
  FOREIGN KEY (session_id, supp_of) REFERENCES interview_turn (session_id, item);
ALTER TABLE interview_turn DROP CONSTRAINT interview_turn_kind_check;
ALTER TABLE interview_turn ADD CONSTRAINT interview_turn_kind_check CHECK (kind IN ('q1','q2','main','retry','f1','f2','supp'));
-- 깊이: 보충 질문은 원래 문항의 깊이(0~2)를 이어받는다
ALTER TABLE interview_turn DROP CONSTRAINT interview_turn_check1;
ALTER TABLE interview_turn ADD CONSTRAINT interview_turn_check1 CHECK (track = 'nontech' OR (kind = 'main' AND depth = 0)
  OR (kind = 'retry' AND depth IN (0, 1)) OR (kind = 'f1' AND depth = 1) OR (kind = 'f2' AND depth = 2)
  OR (kind = 'supp' AND depth IN (0, 1, 2)));
ALTER TABLE interview_turn ADD CONSTRAINT interview_turn_supp_check CHECK ((kind = 'supp') = (supp_of IS NOT NULL));

ALTER TABLE interview_result ADD COLUMN provisional boolean NOT NULL DEFAULT false;
ALTER TABLE interview_result ADD COLUMN provisional_reason text;
ALTER TABLE interview_result ADD CONSTRAINT interview_result_provisional_check CHECK (provisional OR provisional_reason IS NULL);
COMMENT ON COLUMN interview_turn.supp_of IS '보충 질문이 원래 문항으로 삼는 item (10문항에 세지 않음, 0033)';
COMMENT ON COLUMN interview_result.provisional IS '미평가 문항이 있어 기술 점수가 확정이 아님 → S3가 보류 (0033)';
