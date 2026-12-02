-- 0039 공고 항목(발표일·코딩 언어·시간)과 문제 내리기 사유 (계정주 11-14 승인: PROPOSAL_0039.md, 답변 11-14)
-- 결정: 발표일은 날짜만, 코딩 시간 기본 90분(범위 10~300), 공고 삭제는 초안·지원자 없음일 때만(코드가 검사, DB 변경 없음), 문제 내리기는 사유·담당관 이메일을 남김.
--       **재가입 제한은 만들지 않는다**(계정주: 권장안 ③ — 진행 중 지원이 있으면 탈퇴를 거절하므로 필요 없음). withdrawn_emails 표 없음.

-- (1) 공고: 발표일·코딩 언어·시간. 지원자가 생긴 뒤에는 코딩 언어·시간을 고칠 수 없다(ADM-020 '잠금').
ALTER TABLE job_postings
  ADD COLUMN announce_on    date,                                                   -- 결과 발표 예정일(응시 완료 화면에 표시). 비어 있으면 표시하지 않음
  ADD COLUMN coding_minutes smallint NOT NULL DEFAULT 90 CHECK (coding_minutes BETWEEN 10 AND 300),
  ADD COLUMN coding_langs   text[]   NOT NULL DEFAULT '{python,java}' CHECK (coding_langs <@ ARRAY['python', 'java'] AND cardinality(coding_langs) >= 1);
COMMENT ON COLUMN job_postings.coding_langs IS '코딩 테스트에서 쓸 수 있는 언어(0039). 필수 언어(required_langs: 이력서 하드 필터)와는 다른 값이다';

CREATE FUNCTION guard_posting_coding() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.coding_minutes IS DISTINCT FROM OLD.coding_minutes OR NEW.coding_langs IS DISTINCT FROM OLD.coding_langs)
     AND EXISTS (SELECT 1 FROM applications WHERE posting_code = OLD.posting_code) THEN
    RAISE EXCEPTION 'POSTING_CODING_LOCKED: 공고 % 는 지원자가 있어 코딩 언어·시간을 고칠 수 없습니다', OLD.posting_code;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER job_postings_coding_lock BEFORE UPDATE OF coding_minutes, coding_langs ON job_postings FOR EACH ROW EXECUTE FUNCTION guard_posting_coding();

-- (2) 문제 내리기 사유(ADM-035): 사유·담당관·시각. 내린(retired) 문제만 값이 있다.
ALTER TABLE coding_problem ADD COLUMN retired_at timestamptz, ADD COLUMN retired_by text, ADD COLUMN retire_reason text;
UPDATE coding_problem SET retired_at = coalesce(approved_at, created_at), retired_by = 'system:0039', retire_reason = '(0039 이전 기록)' WHERE status = 'retired';
ALTER TABLE coding_problem ADD CONSTRAINT coding_problem_retire_cols CHECK (
  (status = 'retired') = (retired_at IS NOT NULL AND btrim(coalesce(retire_reason, '')) <> '' AND btrim(coalesce(retired_by, '')) <> ''));

-- 시험에 쓰인 판본은 고치지 않고 status → retired 만 허용(0020)했다: 내리기 사유 칸은 그 변경에 함께 들어갈 수 있어야 한다.
DO $$
DECLARE d text;
BEGIN
  d := pg_get_functiondef('guard_coding_problem'::regproc);
  d := replace(d, $q$(to_jsonb(NEW) - 'status') = (to_jsonb(OLD) - 'status')$q$,
                  $q$(to_jsonb(NEW) - 'status' - 'retired_at' - 'retired_by' - 'retire_reason') = (to_jsonb(OLD) - 'status' - 'retired_at' - 'retired_by' - 'retire_reason')$q$);
  IF d NOT LIKE '%retire_reason%' THEN
    RAISE EXCEPTION '0039: guard_coding_problem 의 내리기 허용 식을 찾지 못했습니다';
  END IF;
  EXECUTE d;
END $$;
