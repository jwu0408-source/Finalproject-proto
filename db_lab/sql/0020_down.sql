-- 0020 되돌리기 (코딩 기록이 모두 지워진다)
DROP TABLE coding_result, coding_review, coding_submission, coding_attempt, coding_case, coding_wrong_code, coding_problem, coding_session;
DROP FUNCTION guard_coding_result(), guard_coding_attempt(), guard_coding_session(), guard_coding_problem_parts(),
              guard_coding_problem(), coding_problem_used(text, integer);
