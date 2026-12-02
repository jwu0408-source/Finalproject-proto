-- 0031 되돌리기 (PAD·지표 값·판 표, 시스템 결정 검사가 지워진다)
DROP TRIGGER screening_decisions_system ON screening_decisions;
DROP TRIGGER final_decisions_system ON final_decisions;
DROP FUNCTION guard_system_decision();
ALTER TABLE coding_invite DROP CONSTRAINT coding_invite_once;
COMMENT ON COLUMN coding_invite.revoked_at IS NULL;
ALTER TABLE device_check ALTER COLUMN phase DROP DEFAULT;
ALTER TABLE device_check DROP CONSTRAINT device_check_phase_check;
ALTER TABLE device_check ADD CONSTRAINT device_check_phase_check CHECK (phase IN ('coding','interview'));
UPDATE job_postings SET headcount = NULL, headcount_note = 'HRQ-BE-TKT 신입 2명을 JP-BE-03과 나눔 (나눔 미정)' WHERE posting_code = 'JP-BE-02';
UPDATE job_postings SET headcount = NULL, headcount_note = 'HRQ-BE-TKT 신입 2명을 JP-BE-02와 나눔 (나눔 미정)' WHERE posting_code = 'JP-BE-03';
COMMENT ON COLUMN hiring_policy.retain_days IS NULL;
COMMENT ON COLUMN job_postings.close_at IS '전형 마감: 이 시각까지 미응시 = no_show, 응시 링크 만료 상한 (0030)';
COMMENT ON COLUMN job_postings.closed_at IS '담당자 재량 마감: 넣은 뒤 고치지 않음(POSTING_CLOSE_IMMUTABLE). 마감 = least(close_at, closed_at)';
DROP VIEW v_interview_affect_trait_z, v_interview_emotion_avg, v_interview_affect_avg;
CREATE VIEW v_interview_affect_avg AS
SELECT v.session_id, v.modality, v.axis, x.name AS axis_name, x.ord,
       avg(v.value)::real AS value, count(*) AS items
FROM interview_affect_value v
JOIN interview_affect a USING (session_id, item)
JOIN affect_axis x ON x.key = v.axis AND x.active
WHERE NOT a.low_sample
GROUP BY v.session_id, v.modality, v.axis, x.name, x.ord;


DROP TRIGGER interview_affect_value_kind ON interview_affect_value;
DROP TABLE interview_affect_trait, interview_affect_pad;
DROP TRIGGER pad_map_kind ON pad_map;
DROP FUNCTION guard_affect_axis_kind();
CREATE OR REPLACE FUNCTION guard_interview_affect() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text; bad text;
BEGIN
  SELECT status INTO st FROM interview_affect_run WHERE session_id = NEW.session_id;
  IF st IS DISTINCT FROM 'done' THEN
    RAISE EXCEPTION 'AFFECT_NOT_ALLOWED: 세션 % 감정 분석 상태 % (동의·켜짐·완료일 때만 저장)', NEW.session_id, coalesce(st, '없음');
  END IF;
  SELECT t INTO bad FROM unnest(NEW.top_axes) t WHERE t NOT IN (SELECT key FROM affect_axis) LIMIT 1;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'AFFECT_AXIS: % 은 affect_axis 키가 아닙니다', bad;
  END IF;
  RETURN NEW;
END $$;
ALTER TABLE interview_affect_run DROP CONSTRAINT interview_affect_run_agent_tool_calls_check;
ALTER TABLE interview_affect_run ADD CONSTRAINT interview_affect_run_agent_tool_calls_check CHECK (agent_tool_calls BETWEEN 0 AND 12);
ALTER TABLE interview_affect_run DROP CONSTRAINT interview_affect_run_versions;
ALTER TABLE interview_affect_run DROP COLUMN pad_map_version, DROP COLUMN trait_formula_version;
DROP TABLE pad_map, trait_formula_version, pad_map_version;
DELETE FROM affect_axis WHERE kind = 'trait';
ALTER TABLE affect_axis DROP COLUMN kind;
COMMENT ON COLUMN interview_affect.voice_seconds IS NULL;
COMMENT ON COLUMN interview_affect.voice_unknown IS NULL;
COMMENT ON COLUMN interview_affect.distance IS NULL;
COMMENT ON COLUMN interview_affect.top_axes IS NULL;
COMMENT ON COLUMN interview_affect_run.voice_model IS NULL;
COMMENT ON TABLE interview_affect_value IS NULL;
