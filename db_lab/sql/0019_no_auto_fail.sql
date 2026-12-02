-- 11-09 18:02 계정주: 필수 요건이 안 맞아도 자동 탈락은 하지 않는다
--   필수 언어(Python·Java) 미보유 = '필수 요건 없음'으로 기록, 경력이 공고 범위 밖 = 비고로 남겨 면접 담당자가 보게 한다
--   계정주 선택: 비고 = 공고 범위 밖일 때 / 기존 screen_failed = submitted로 되돌림 / 상태 값은 남기고 전이만 막음
-- 판정은 그대로 v_hard_filter(SQL). screen.py가 screening_filters.note에 비고를 쓴다. 결정은 담당관.
ALTER TABLE screening_filters ADD COLUMN note text;
COMMENT ON COLUMN screening_filters.note IS
  '면접 담당자용 비고 (11-09): 필수 요건 없음(언어) / 공고 경력 범위와 다름 / 면접관 확인(미판정 경력). 통과면 NULL';

-- 자동 탈락 전이 없앰 (값 screen_failed는 옛 기록용으로 CHECK에 남김)
DELETE FROM status_transitions WHERE from_status = 'submitted' AND to_status = 'screen_failed';

-- 기존 자동 탈락 건 → submitted (이 migration 안에서만 쓰는 전이를 잠깐 넣었다 뺀다)
INSERT INTO status_transitions VALUES ('screen_failed', 'submitted', '0019 되돌림 (migration 전용)');
UPDATE applications SET status = 'submitted' WHERE status = 'screen_failed';
DELETE FROM status_transitions WHERE from_status = 'screen_failed' AND to_status = 'submitted';
