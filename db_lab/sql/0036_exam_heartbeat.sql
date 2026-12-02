-- 0036 응시 접속 신호(heartbeat) (계정주 11-13 승인: PROPOSAL_0036.md)
-- 결정: 응시 중 판정 값을 둘로 나눈다. exam.inactive_minutes(5) = 접속 신호가 이만큼 없으면 끊김(코딩도 입력이 아니라 신호 기준),
--       exam.after_deadline_grace_minutes(30) = 기간 끝 뒤 응시 중인 세션이 마칠 수 있는 최대 추가 시간(넘으면 접속 중이어도 끊김으로 보고 D3 불참).
-- 신호는 지원 건마다 한 줄, 마지막 시각만 둔다(이력·영상·입력 내용 없음). 끊김·추가 시간 판정에만 쓰고 점수·순위·상태 전이와 무관하다.
-- 0035의 v_posting_close_due.last_activity_at(제출·답변·세션 시작 기준)과 exam.active_grace_minutes 는 이 작업에서 없앤다.

CREATE TABLE exam_heartbeat (
  application_id bigint PRIMARY KEY REFERENCES applications (application_id) ON DELETE CASCADE,
  phase          text NOT NULL CHECK (phase IN ('coding', 'interview')),
  last_seen_at   timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE exam_heartbeat IS '응시 중 접속 신호의 마지막 시각 (0036). 화면이 exam.heartbeat_seconds 마다 보낸다(같은 키 upsert). 끊김·기간 뒤 추가 시간 판정에만 쓴다 — 점수·순위·상태 전이와 무관';

-- 칸이 바뀌므로 DROP 후 다시 만든다(이 뷰를 읽는 다른 뷰는 없다).
DROP VIEW v_posting_close_due;
CREATE VIEW v_posting_close_due AS
SELECT a.posting_code, posting_closed_at(a.posting_code) AS closed_at, a.application_id, a.status,
       (SELECT h.last_seen_at FROM exam_heartbeat h WHERE h.application_id = a.application_id) AS last_seen_at
FROM applications a
WHERE a.status IN ('invite_sent', 'coding', 'interview') AND posting_closed(a.posting_code);
COMMENT ON VIEW v_posting_close_due IS '마감됐는데 응시 중 건이 남은 공고의 멈춘 건 (0030). last_seen_at(0036) = 마지막 접속 신호. 스케줄러가 신호가 inactive_minutes 안이고 closed_at + after_deadline_grace_minutes 안이면 이번엔 제외한다';
