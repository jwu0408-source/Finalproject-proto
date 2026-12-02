-- 0019 되돌리기: 자동 탈락 전이를 되살리고 note 칸을 지운다. 되돌린 지원 건은 다시 탈락시키지 않는다(load.screen을 옛 판으로 다시 돌릴 것).
INSERT INTO status_transitions VALUES ('submitted', 'screen_failed', '하드 필터 탈락 (screen.py, SQL)')
  ON CONFLICT DO NOTHING;
ALTER TABLE screening_filters DROP COLUMN note;
