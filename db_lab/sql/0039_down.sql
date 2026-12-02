-- 0039 되돌리기. 새 칸에 값이 있으면(발표일·기본이 아닌 코딩 설정·내린 문제) 지우지 않고 멈춘다.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM job_postings WHERE announce_on IS NOT NULL OR coding_minutes <> 90 OR coding_langs <> '{python,java}')
     OR EXISTS (SELECT 1 FROM coding_problem WHERE retired_at IS NOT NULL AND retired_by <> 'system:0039') THEN
    RAISE EXCEPTION 'DOWN_0039_HAS_DATA: 발표일·코딩 설정·문제 내리기 기록이 있어 되돌릴 수 없습니다';
  END IF;
END $$;
DO $$
DECLARE d text;
BEGIN
  d := pg_get_functiondef('guard_coding_problem'::regproc);
  d := replace(d, $q$(to_jsonb(NEW) - 'status' - 'retired_at' - 'retired_by' - 'retire_reason') = (to_jsonb(OLD) - 'status' - 'retired_at' - 'retired_by' - 'retire_reason')$q$,
                  $q$(to_jsonb(NEW) - 'status') = (to_jsonb(OLD) - 'status')$q$);
  EXECUTE d;
END $$;
ALTER TABLE coding_problem DROP CONSTRAINT coding_problem_retire_cols;
ALTER TABLE coding_problem DROP COLUMN retire_reason, DROP COLUMN retired_by, DROP COLUMN retired_at;
DROP TRIGGER job_postings_coding_lock ON job_postings;
DROP FUNCTION guard_posting_coding();
ALTER TABLE job_postings DROP COLUMN coding_langs, DROP COLUMN coding_minutes, DROP COLUMN announce_on;
