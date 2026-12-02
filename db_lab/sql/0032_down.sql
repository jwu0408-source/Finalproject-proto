-- 0032 되돌리기 (handoff 표와 검사가 지워진다)
DROP TRIGGER handoff_guard ON handoff;
DROP FUNCTION guard_handoff();
DROP TABLE handoff;
