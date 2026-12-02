-- 11-07 16:14 이력서 세션 요청 (아키텍처 9절 #15, 계정주 16:21): screening_labels.kind 옛 값 정리
--   요건 = v_posting_requirements, kind = required | preferred. core·experience(HRQ s2 시절 값)는 더 받지 않는다.
--   옛 값 행이 남아 있으면 지우지 않고 멈춘다 (평가 결과를 조용히 버리지 않음).
DO $$
DECLARE n bigint;
BEGIN
  SELECT count(*) INTO n FROM screening_labels WHERE kind IN ('core','experience');
  IF n > 0 THEN
    RAISE EXCEPTION 'LABEL_KIND_LEGACY: screening_labels에 core·experience 행이 % 건 있습니다. 그 평가를 다시 돌리거나 지운 뒤 올리세요', n;
  END IF;
END $$;

ALTER TABLE screening_labels DROP CONSTRAINT screening_labels_kind_check;
ALTER TABLE screening_labels ADD CONSTRAINT screening_labels_kind_check CHECK (kind IN ('required','preferred'));
