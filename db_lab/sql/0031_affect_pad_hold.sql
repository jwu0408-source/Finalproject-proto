-- 0031 감정 = 얼굴만·PAD 5지표 + 보류 3일 자동 불합격·재발송 없음·장치 점검 화상 직전 (11-11)
-- 종합 평가 세션 18:2x 「감정: 얼굴만·PAD 5지표」(S3 TRD v0.2 5.3, 계정주 D26·D27·18:22)
--   DeepFace 7감정 → PAD(P·A·D −1~1) → 표정 기반 지표 5개(0~100). 방사형 = 5지표(계정주 18:2x 확인: 18:2x가 최신)
--   affect_agent = 도구 ≤ 2 · LLM ≤ 3 (설명만). 목소리·얼굴↔목소리 거리는 사용 안 함 [대체됨 0025]
-- 종합 TRD 세션 18:1x 「남은 결정 정리」 DB 몫
--   ① 보류 3일 지나면 자동 불합격(시스템 결정 기록) ② 재발송 없음(발송 1회) ③ 장치 점검 = 화상 직전만
--   ⑤ JP-BE-02 모집 2명 ⑥ 보관 3일 확정·공고 종료 = 담당관(closed_at) ⑦ 장치 조치 칸 없음
--   ④ '감정 대조 에이전트 기록 안 씀'은 18:2x(설명용 affect_agent 유지)로 대체 — affect_note·agent 칸은 그대로 씀

-- ═══ A. 감정 ═══════════════════════════════════════════════

-- 1. 축: 감정 원값(7) / 표정 기반 지표(5)
ALTER TABLE affect_axis ADD COLUMN kind text NOT NULL DEFAULT 'emotion' CHECK (kind IN ('emotion','trait'));
ALTER TABLE affect_axis ALTER COLUMN kind DROP DEFAULT;
INSERT INTO affect_axis (key, name, ord, active, kind) VALUES
 ('confidence','자신감',11,true,'trait'), ('stability','안정감',12,true,'trait'), ('tension','긴장',13,true,'trait'),
 ('openness','개방성',14,true,'trait'), ('passion','열정',15,true,'trait');
COMMENT ON COLUMN affect_axis.kind IS 'emotion = DeepFace 7감정 원값 축, trait = 방사형 지표 5개(표정 기반 관찰값, 0031)';

-- 2. PAD 좌표표 (판마다, 출처 필수). 값은 실험실이 문헌 확인 후 넣음 — 코드에 적지 않음
CREATE TABLE pad_map_version (
  version    text PRIMARY KEY,
  source     text NOT NULL CHECK (btrim(source) <> ''),     -- 문헌 출처
  note       text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE pad_map (
  version text NOT NULL REFERENCES pad_map_version,
  emotion text NOT NULL REFERENCES affect_axis,
  p real NOT NULL CHECK (p BETWEEN -1 AND 1),
  a real NOT NULL CHECK (a BETWEEN -1 AND 1),
  d real NOT NULL CHECK (d BETWEEN -1 AND 1),
  PRIMARY KEY (version, emotion)
);
-- 지표 식 판 (식 자체는 코드, 판 이름·설명은 여기. 가설 → 실험 후 확정)
CREATE TABLE trait_formula_version (
  version    text PRIMARY KEY,
  description text NOT NULL,       -- 예: 자신감 ← D↑ / 안정감 ← A↓·P≥0 / 긴장 ← A↑·P↓ / 개방성 ← P↑·D 중간 / 열정 ← P↑·A↑
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE interview_affect_run ADD COLUMN pad_map_version text REFERENCES pad_map_version;
ALTER TABLE interview_affect_run ADD COLUMN trait_formula_version text REFERENCES trait_formula_version;
-- 완료(done)면 두 판이 있어야 함. NOT VALID = 0031 전 행은 검사하지 않고 새 행·고친 행만
ALTER TABLE interview_affect_run ADD CONSTRAINT interview_affect_run_versions
  CHECK (status <> 'done' OR (pad_map_version IS NOT NULL AND trait_formula_version IS NOT NULL)) NOT VALID;
-- affect_agent 상한 (18:22): 도구 ≤ 2, LLM ≤ 3
ALTER TABLE interview_affect_run DROP CONSTRAINT interview_affect_run_agent_tool_calls_check;
ALTER TABLE interview_affect_run ADD CONSTRAINT interview_affect_run_agent_tool_calls_check CHECK (agent_tool_calls BETWEEN 0 AND 2);

-- 3. 문항별 PAD·지표
CREATE TABLE interview_affect_pad (
  session_id bigint NOT NULL,
  item       smallint NOT NULL,
  p real NOT NULL CHECK (p BETWEEN -1 AND 1),
  a real NOT NULL CHECK (a BETWEEN -1 AND 1),
  d real NOT NULL CHECK (d BETWEEN -1 AND 1),
  PRIMARY KEY (session_id, item),
  FOREIGN KEY (session_id, item) REFERENCES interview_affect ON DELETE CASCADE
);
CREATE TABLE interview_affect_trait (
  session_id bigint NOT NULL,
  item       smallint NOT NULL,
  trait      text NOT NULL REFERENCES affect_axis,
  value      real NOT NULL CHECK (value BETWEEN 0 AND 100),
  PRIMARY KEY (session_id, item, trait),
  FOREIGN KEY (session_id, item) REFERENCES interview_affect ON DELETE CASCADE
);

-- 4. 목소리·거리 칸 사용 안 함 [대체됨 0025]
COMMENT ON COLUMN interview_affect.voice_seconds IS '사용 안 함 (0031: 목소리 감정 제외)';
COMMENT ON COLUMN interview_affect.voice_unknown IS '사용 안 함 (0031)';
COMMENT ON COLUMN interview_affect.distance IS '사용 안 함 (0031: 얼굴↔목소리 거리 [대체됨] → 지표 z값, v_interview_affect_trait_z)';
COMMENT ON COLUMN interview_affect.top_axes IS '사용 안 함 (0031)';
COMMENT ON COLUMN interview_affect_run.voice_model IS '사용 안 함 (0031)';
COMMENT ON TABLE interview_affect_value IS '감정 원값(DeepFace 얼굴 7감정). 0031부터 face 행만 받음. 채점·judge 입력 아님';

-- 5. 검사: 새 행은 얼굴만, 축 종류 맞춤
CREATE OR REPLACE FUNCTION guard_interview_affect() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM interview_affect_run WHERE session_id = NEW.session_id;
  IF st IS DISTINCT FROM 'done' THEN
    RAISE EXCEPTION 'AFFECT_NOT_ALLOWED: 세션 % 감정 분석 상태 % (동의·켜짐·완료일 때만 저장)', NEW.session_id, coalesce(st, '없음');
  END IF;
  IF NEW.voice_seconds IS NOT NULL OR NEW.voice_unknown IS NOT NULL OR NEW.distance IS NOT NULL OR cardinality(NEW.top_axes) > 0 THEN
    RAISE EXCEPTION 'AFFECT_VOICE_UNUSED: 목소리·얼굴↔목소리 거리 칸은 사용 안 함 (0031)';
  END IF;
  RETURN NEW;
END $$;

CREATE FUNCTION guard_affect_axis_kind() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE k text; ax text; want text;
BEGIN
  IF TG_TABLE_NAME = 'interview_affect_value' THEN
    IF NEW.modality <> 'face' THEN
      RAISE EXCEPTION 'AFFECT_VOICE_UNUSED: 목소리 감정은 사용 안 함 (0031)';
    END IF;
    ax := NEW.axis;
  ELSIF TG_TABLE_NAME = 'pad_map' THEN
    ax := NEW.emotion;
  ELSE
    ax := NEW.trait;
  END IF;
  SELECT kind INTO k FROM affect_axis WHERE key = ax;
  want := CASE WHEN TG_TABLE_NAME = 'interview_affect_trait' THEN 'trait' ELSE 'emotion' END;
  IF k IS DISTINCT FROM want THEN
    RAISE EXCEPTION 'AFFECT_AXIS: % 은 % 표에 쓸 수 없는 축입니다 (종류 %)', ax, TG_TABLE_NAME, coalesce(k, '없음');
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER interview_affect_value_kind BEFORE INSERT OR UPDATE ON interview_affect_value FOR EACH ROW EXECUTE FUNCTION guard_affect_axis_kind();
CREATE TRIGGER interview_affect_trait_kind BEFORE INSERT OR UPDATE ON interview_affect_trait FOR EACH ROW EXECUTE FUNCTION guard_affect_axis_kind();
CREATE TRIGGER pad_map_kind BEFORE INSERT OR UPDATE ON pad_map FOR EACH ROW EXECUTE FUNCTION guard_affect_axis_kind();

-- 6. 뷰: 방사형 = 지표 5개 평균·표준편차 (표본 부족 문항 제외) [대체됨 0025: 7감정 × 얼굴·목소리 평균]
DROP VIEW v_interview_affect_avg;
CREATE VIEW v_interview_affect_avg AS
SELECT t.session_id, t.trait, x.name AS trait_name, x.ord,
       avg(t.value)::real AS value, coalesce(stddev_samp(t.value), 0)::real AS sd, count(*) AS items
FROM interview_affect_trait t
JOIN interview_affect a USING (session_id, item)
JOIN affect_axis x ON x.key = t.trait AND x.active
WHERE NOT a.low_sample
GROUP BY t.session_id, t.trait, x.name, x.ord;
COMMENT ON VIEW v_interview_affect_avg IS '방사형(표정 기반 지표 5개) 면접 전체 평균·표준편차. 참고 수치, 채점·judge·순위 입력 아님';

-- 감정 원값 7개 평균 (상세용)
CREATE VIEW v_interview_emotion_avg AS
SELECT v.session_id, v.axis AS emotion, x.name AS emotion_name, x.ord, avg(v.value)::real AS value, count(*) AS items
FROM interview_affect_value v
JOIN interview_affect a USING (session_id, item)
JOIN affect_axis x ON x.key = v.axis AND x.active AND x.kind = 'emotion'
WHERE NOT a.low_sample AND v.modality = 'face'
GROUP BY v.session_id, v.axis, x.name, x.ord;

-- 문항별 지표 z값 (평소에서 벗어난 문항 = list_shift 도구). 표준편차 0이면 z = 0
CREATE VIEW v_interview_affect_trait_z AS
SELECT t.session_id, t.item, t.trait, t.value, m.value AS mean, m.sd,
       CASE WHEN m.sd > 0 THEN ((t.value - m.value) / m.sd)::real ELSE 0 END AS z,
       a.low_sample
FROM interview_affect_trait t
JOIN interview_affect a USING (session_id, item)
JOIN v_interview_affect_avg m ON m.session_id = t.session_id AND m.trait = t.trait;

-- ═══ B. 보류 3일 자동 불합격 (18:1x ①) ═══════════════════════
-- 시스템 결정 기록: decided_by = 'system:hold_expired', decision = reject, 최근 결정이 보류이고 hold_days가 지났을 때만.
-- 그 밖의 'system:' 결정자는 거부(사람 결정과 섞이지 않게). 안내 대상(v_notice_due)에는 reject로 올라감.
CREATE FUNCTION guard_system_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d text; at timestamptz;
BEGIN
  IF NEW.decided_by NOT LIKE 'system:%' THEN
    RETURN NEW;
  END IF;
  IF NEW.decided_by <> 'system:hold_expired' OR NEW.decision <> 'reject' THEN
    RAISE EXCEPTION 'SYSTEM_DECISION: 시스템 결정은 system:hold_expired 의 reject 만 허용 (%·%)', NEW.decided_by, NEW.decision;
  END IF;
  IF TG_TABLE_NAME = 'screening_decisions' THEN
    SELECT decision, decided_at INTO d, at FROM v_latest_decision WHERE application_id = NEW.application_id;
  ELSE
    SELECT decision, decided_at INTO d, at FROM v_latest_final_decision WHERE application_id = NEW.application_id;
  END IF;
  IF d IS DISTINCT FROM 'hold' OR at + make_interval(days => (SELECT hold_days FROM hiring_policy)) > now() THEN
    RAISE EXCEPTION 'HOLD_NOT_EXPIRED: application % 은 보류 % 일이 지나지 않았습니다 (최근 결정 %)',
      NEW.application_id, (SELECT hold_days FROM hiring_policy), coalesce(d, '없음');
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER screening_decisions_system BEFORE INSERT ON screening_decisions FOR EACH ROW EXECUTE FUNCTION guard_system_decision();
CREATE TRIGGER final_decisions_system BEFORE INSERT ON final_decisions FOR EACH ROW EXECUTE FUNCTION guard_system_decision();

-- ═══ C. 응시 안내·장치 점검·공고 ══════════════════════════════
-- ② 재발송 없음: 지원 건당 발송 1회 [대체됨 0026: 살아 있는 링크 1개 + revoked_at 재발급]
ALTER TABLE coding_invite ADD CONSTRAINT coding_invite_once UNIQUE (application_id);
COMMENT ON COLUMN coding_invite.revoked_at IS '사용 안 함 (0031: 재발송 없음, 지원 건당 1회). 현장 응시는 같은 링크로';
-- ③ 장치 점검 = 화상 직전 한 번(최대 3회) [대체됨 0030: coding·interview]
ALTER TABLE device_check DROP CONSTRAINT device_check_phase_check;
ALTER TABLE device_check ADD CONSTRAINT device_check_phase_check CHECK (phase = 'interview');
ALTER TABLE device_check ALTER COLUMN phase SET DEFAULT 'interview';
-- ⑤ 모집 인원: HRQ-BE-TKT 신입 2명 = JP-BE-02 (C5)
UPDATE job_postings SET headcount = 2, headcount_note = 'HRQ-BE-TKT 신입 2명 (계정주 11-11 C5: 모두 JP-BE-02)' WHERE posting_code = 'JP-BE-02';
UPDATE job_postings SET headcount = NULL, headcount_note = 'HRQ-BE-TKT 신입 2명은 JP-BE-02에 (계정주 11-11 C5), 이 공고 인원 없음' WHERE posting_code = 'JP-BE-03';
-- ⑥ 보관 3일 확정, 공고 종료 = 담당관이 닫음
COMMENT ON COLUMN hiring_policy.retain_days IS '불합격·불참 보관 일수. 3일 확정 (계정주 11-11 B1)';
COMMENT ON COLUMN job_postings.closed_at IS '공고 종료 = 담당관이 직접 닫음 (계정주 11-11 A5). 넣은 뒤 고치지 않음. 마감 = least(close_at, closed_at)';
COMMENT ON COLUMN job_postings.close_at IS '선택: 미리 정한 전형 마감 (없으면 담당관이 closed_at으로 닫음)';
