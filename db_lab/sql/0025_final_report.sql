-- 0025 종합(S3) 보고서·감정 참고 저장 (11-11 종합 평가 세션 요청 「S3 초안」, S3 TRD v0.1 5·6절)
-- 계정주 결정: D3 RAG 없음 · D4 점수 다시 계산 안 함 · D6 종합 점수 없음(코딩 3번 점수·tech_score 따로)
--   D12 감정 = 참고 수치, judge·채점 입력 아님 · D14 DeepFace + emotion2vec+ 공통 7축 · D15 affect_agent 온프레미스
--   D16 화면 'AI 추천(참고)' = S3 결론 하나, S2 추천은 '상세' 화상 칸 · 11-10 단일 회사 가정(tenant 칸 없음)
-- 숫자(점수)는 보고서에 복사하지 않고 뷰가 원 표에서 읽는다(값은 한 곳에만).
-- 보고서는 지원 건당 1개, 넣은 뒤 고치지 않음(재생성은 지금 막음, 필요하면 판 칸 추가).

-- ─── 1. 상태: interview → report_ready → final_pass·final_fail ─────────
ALTER TABLE applications DROP CONSTRAINT applications_status_check;
ALTER TABLE applications ADD CONSTRAINT applications_status_check CHECK (status IN (
  'submitted', 'screen_failed', 'screen_rejected', 'screen_passed', 'coding_waiting', 'scheduled',
  'coding', 'interview', 'report_ready', 'final_pass', 'final_fail', 'withdrawn'));

DELETE FROM status_transitions WHERE from_status = 'interview' AND to_status IN ('final_pass', 'final_fail');
INSERT INTO status_transitions VALUES
 ('interview',    'report_ready', '종합 보고서 저장됨 (S3 report 노드)'),
 ('report_ready', 'final_pass',   '최종 합격'),
 ('report_ready', 'final_fail',   '최종 불합격'),
 ('report_ready', 'withdrawn',    '지원 철회');

-- ─── 2. 종합 보고서 ─────────────────────────────────────────
CREATE TABLE final_report (
  report_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL UNIQUE REFERENCES applications(application_id),   -- 지금 1회
  interview_session_id bigint NOT NULL UNIQUE REFERENCES interview_session,
  graph_version  text NOT NULL,
  corpus_version text NOT NULL REFERENCES corpus_versions,   -- = 화상 세션 판 (트리거)
  status         text NOT NULL CHECK (status IN ('ok','delayed')),   -- delayed = judge 실패 '보고서 지연' (수치·문항표만)
  checks         jsonb NOT NULL DEFAULT '[]',     -- 확인 필요 (코드 checks 노드). judge contradictions는 judge 안
  judge          jsonb,                           -- FinalJudge (4.2) verify 뒤 남은 항목. 실험 중 바뀌므로 칸으로 펼치지 않음
  conclusion     text CHECK (conclusion IN ('recommend','extra_interview','not_recommend','hold')),   -- AI 추천(참고). NULL = 강점·약점 모두 빔
  conclusion_reason text,
  auto_hold      boolean NOT NULL DEFAULT false,  -- V5·V7 재요청 뒤에도 걸려 자동 보류
  verify         jsonb NOT NULL DEFAULT '{}',     -- V1~V9 결과·버린 항목
  flags          jsonb NOT NULL DEFAULT '{}',     -- 빠진 단계('없음'), phase·graph_version 불일치 등
  llm_provider   text CHECK (llm_provider IN ('anthropic','openai','ollama')),
  llm_model      text, prompt_version text,
  judge_calls    smallint NOT NULL DEFAULT 0 CHECK (judge_calls BETWEEN 0 AND 3),   -- 최초 1 + 형식 1 + verify 1
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (status = 'ok' OR (judge IS NULL AND conclusion IS NULL)),
  CHECK (conclusion IS NULL OR btrim(coalesce(conclusion_reason, '')) <> ''),
  CHECK (NOT auto_hold OR conclusion = 'hold')
);

-- 근거 (FinalJudge의 refs). id는 src마다 다름: turn = 화상 item, coding = 문항 1·2·3, screening = 1차 요건 ID, resume = resume_text_units.unit_id
CREATE TABLE final_report_ref (
  report_id  bigint NOT NULL REFERENCES final_report ON DELETE CASCADE,
  section    text NOT NULL CHECK (section IN ('tech_strength','tech_weakness','nontech','contradiction','conclusion')),
  ord        smallint NOT NULL CHECK (ord >= 1),   -- 그 칸 안 항목 순번
  n          smallint NOT NULL CHECK (n >= 1),     -- 항목 안 근거 순번
  src        text NOT NULL CHECK (src IN ('turn','coding','screening','resume')),
  ref_id     text NOT NULL,
  quote      text,                                 -- 지원자 답변·이력서 원문 (문자열 대조는 코드 V1·V9)
  talent_id  text,                                 -- nontech 칸만: TAL-02 항목 ID (목록 검사는 코드 V2)
  PRIMARY KEY (report_id, section, ord, n),
  CHECK ((section = 'nontech') = (talent_id IS NOT NULL))
);

-- ─── 3. LLM 호출 감사 (judge·affect_agent) ─────────────────────
-- judge는 보고서보다 먼저 불리므로 report_id가 아니라 지원 건으로 묶는다.
CREATE TABLE final_report_llm_call (
  call_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
  node           text NOT NULL CHECK (node IN ('judge','affect_agent')),
  attempt        smallint NOT NULL CHECK (attempt BETWEEN 1 AND 3),
  provider       text NOT NULL CHECK (provider IN ('anthropic','openai','ollama')),
  model          text NOT NULL,
  min_tier       smallint NOT NULL CHECK (min_tier BETWEEN 0 AND 3),   -- 프롬프트에 들어간 최소 tier
  input_hash     text,                           -- 감정 값을 바꿔도 judge 입력 해시가 같아야 함(코드 테스트)
  input_tokens integer, output_tokens integer, latency_ms integer,
  retries        smallint NOT NULL DEFAULT 0,
  fail_reason    text,
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (node <> 'affect_agent' OR provider = 'ollama')   -- 생체정보에서 나온 값은 온프레미스만 (D15)
);
-- tier 1·2가 들어간 호출이 외부 API로 간 건 = 0 이어야 함 (S2 v_interview_confidential_external과 같은 모양)
CREATE VIEW v_final_confidential_external AS
SELECT * FROM final_report_llm_call WHERE min_tier IN (1, 2) AND provider <> 'ollama';

-- ─── 4. 최종 결정이 본 보고서 ────────────────────────────────
ALTER TABLE final_decisions ADD COLUMN report_id bigint REFERENCES final_report;

-- ─── 5. 감정 참고 (D5·D12·D14·D15) — 채점·judge 입력 아님 ───────────
-- 축: 공통 7축(Q2 미정이라 표로, 바꾸면 행만 고침). name은 화면 표시용(화면 정의서에서 관찰값 이름으로)
CREATE TABLE affect_axis (
  key    text PRIMARY KEY,
  name   text NOT NULL,
  ord    smallint NOT NULL UNIQUE,
  active boolean NOT NULL DEFAULT true
);
INSERT INTO affect_axis VALUES
 ('angry','화남',1,true), ('disgust','혐오',2,true), ('fear','두려움',3,true), ('happy','기쁨',4,true),
 ('sad','슬픔',5,true), ('surprise','놀람',6,true), ('neutral','중립',7,true);

-- 세션 단위: 동의·켜짐·모델 판·일괄 작업 결과·affect_agent 상한
CREATE TABLE interview_affect_run (
  session_id     bigint PRIMARY KEY REFERENCES interview_session ON DELETE CASCADE,
  consent        boolean NOT NULL,               -- 감정 분석 동의 (생체정보 동의 FR-02와 따로)
  enabled        boolean NOT NULL,               -- settings.affect_enabled 사본 (판매 지역별 끔, Q3 전 기본 꺼짐)
  status         text NOT NULL CHECK (status IN ('done','failed','no_consent','disabled')),
  face_model     text, face_backend text,        -- DeepFace 판·검출 백엔드 (actions=emotion만)
  voice_model    text,                           -- emotion2vec+ 크기·판
  mapping_version text,                          -- 얼굴 7 · 목소리 9 → 공통 축 매핑표 판
  agent_status   text CHECK (agent_status IN ('done','numbers_only','failed','skipped')),   -- numbers_only = 글 검사 실패, 수치만
  agent_model    text,
  agent_tool_calls smallint CHECK (agent_tool_calls BETWEEN 0 AND 12),
  agent_llm_calls  smallint CHECK (agent_llm_calls BETWEEN 0 AND 3),
  fail_reason    text,
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (enabled OR status = 'disabled'),
  CHECK (consent OR status IN ('no_consent','disabled')),
  CHECK (status = 'done' OR agent_status IS NULL OR agent_status = 'skipped')
);

-- 문항 단위 (interview_turn 1:1): 표본 수·거리
CREATE TABLE interview_affect (
  session_id   bigint NOT NULL,
  item         smallint NOT NULL,
  face_frames  integer NOT NULL CHECK (face_frames >= 0),          -- 뽑은 프레임
  face_found   integer NOT NULL CHECK (face_found >= 0),           -- 얼굴 찾은 프레임 (= 얼굴 표본 수)
  voice_seconds real    CHECK (voice_seconds >= 0),                -- 목소리 표본 길이
  voice_unknown real    CHECK (voice_unknown BETWEEN 0 AND 1),     -- emotion2vec other·unknown 비율 ('판별 불가')
  distance     real     CHECK (distance BETWEEN 0 AND 1),          -- 얼굴↔목소리 Jensen-Shannon 거리 (log2), 도구 값
  top_axes     text[]   NOT NULL DEFAULT '{}',                     -- 차이 큰 축 ≤ 2 (affect_axis 키, 트리거)
  low_sample   boolean  NOT NULL DEFAULT false,                    -- '수치 신뢰 낮음'
  PRIMARY KEY (session_id, item),
  FOREIGN KEY (session_id, item) REFERENCES interview_turn ON DELETE CASCADE,
  CHECK (face_found <= face_frames),
  CHECK (cardinality(top_axes) <= 2)
);

-- 분포 (문항 × 얼굴·목소리 × 축). 재정규화 뒤 값 (합 1은 코드)
CREATE TABLE interview_affect_value (
  session_id bigint NOT NULL,
  item       smallint NOT NULL,
  modality   text NOT NULL CHECK (modality IN ('face','voice')),
  axis       text NOT NULL REFERENCES affect_axis,
  value      real NOT NULL CHECK (value BETWEEN 0 AND 1),
  PRIMARY KEY (session_id, item, modality, axis),
  FOREIGN KEY (session_id, item) REFERENCES interview_affect ON DELETE CASCADE
);

-- affect_agent 글: item NULL = 면접 전체 한 단락. 해석 낱말 금지('신호가 어긋남'까지만) — 코드 검사 + DB 마지막 방어
CREATE TABLE affect_note (
  note_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  session_id bigint NOT NULL REFERENCES interview_session ON DELETE CASCADE,
  item       smallint,
  body       text NOT NULL CHECK (body !~ '(거짓|진실|숨김|숨기|의도|정직)'),
  model      text, prompt_version text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE NULLS NOT DISTINCT (session_id, item),
  FOREIGN KEY (session_id, item) REFERENCES interview_affect ON DELETE CASCADE
);

-- 방사형 = 면접 전체 평균 (표본 부족 문항 제외). 문항별 값은 '상세'에서 interview_affect_value
CREATE VIEW v_interview_affect_avg AS
SELECT v.session_id, v.modality, v.axis, x.name AS axis_name, x.ord,
       avg(v.value)::real AS value, count(*) AS items
FROM interview_affect_value v
JOIN interview_affect a USING (session_id, item)
JOIN affect_axis x ON x.key = v.axis AND x.active
WHERE NOT a.low_sample
GROUP BY v.session_id, v.modality, v.axis, x.name, x.ord;

-- ─── 6. 화면 뷰 (감정 칸 없음) ──────────────────────────────
-- 'AI 추천(참고)' = S3 결론 하나. hold·NULL은 빈칸(1차와 같음). S2 추천·코딩 1·2번 점수는 '상세' 칸.
-- 코딩 3번 점수 = coding_result.q3_scaled (코딩 세션 확인 필요 ①)
CREATE VIEW v_final_report_display AS
SELECT r.report_id, r.application_id, a.posting_code, a.status, r.status AS report_status,
       r.conclusion,
       CASE r.conclusion WHEN 'recommend' THEN '추천' WHEN 'extra_interview' THEN '추가 면접'
                         WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       r.conclusion_reason,
       r.checks,
       r.judge -> 'contradictions'     AS contradictions,
       r.judge -> 'tech_strengths'     AS tech_strengths,
       r.judge -> 'tech_weaknesses'    AS tech_weaknesses,
       r.judge -> 'nontech'            AS nontech,
       r.judge ->> 'overall'           AS overall,
       r.judge -> 'followup_questions' AS followup_questions,
       cr.q3_scaled   AS coding_q3_score,
       ir.tech_score,
       cr.q1_partial  AS detail_coding_q1,
       cr.q2_partial  AS detail_coding_q2,
       ir.recommendation AS detail_interview_recommendation,
       r.flags, r.llm_model, r.prompt_version, r.created_at,
       d.decision AS latest_decision, d.decided_by, d.decided_at
FROM final_report r
JOIN applications a USING (application_id)
LEFT JOIN interview_result ir ON ir.session_id = r.interview_session_id
LEFT JOIN coding_session cs ON cs.application_id = r.application_id
LEFT JOIN coding_result cr ON cr.session_id = cs.session_id
LEFT JOIN v_latest_final_decision d ON d.application_id = r.application_id;

-- 공고별 나란히 (A5): 합산 칸 없음
CREATE VIEW v_final_compare AS
SELECT a.posting_code, a.application_id, a.candidate_id, a.status,
       r.report_id,
       CASE r.conclusion WHEN 'recommend' THEN '추천' WHEN 'extra_interview' THEN '추가 면접'
                         WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       cr.q3_scaled AS coding_q3_score,
       ir.tech_score,
       (SELECT count(*) FROM jsonb_array_elements(coalesce(r.judge -> 'tech_weaknesses', '[]')) w
         WHERE (w ->> 'repeated')::boolean) AS repeated_weaknesses,
       jsonb_array_length(r.checks) + coalesce(jsonb_array_length(r.judge -> 'contradictions'), 0) AS checks_count,
       d.decision AS latest_decision, d.decided_at
FROM final_report r
JOIN applications a USING (application_id)
LEFT JOIN interview_result ir ON ir.session_id = r.interview_session_id
LEFT JOIN coding_session cs ON cs.application_id = r.application_id
LEFT JOIN coding_result cr ON cr.session_id = cs.session_id
LEFT JOIN v_latest_final_decision d ON d.application_id = r.application_id;

-- ═══ 검사 (트리거) ═══════════════════════════════════════════

-- 보고서: 화상 상태에서만, 그 지원 건의 화상 세션, 세션과 같은 판, 넣은 뒤 고치지 않음
CREATE FUNCTION guard_final_report() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text; sapp bigint; sv text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'REPORT_IMMUTABLE: 종합 보고서는 고치거나 지우지 않습니다';
  END IF;
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st <> 'interview' THEN
    RAISE EXCEPTION 'REPORT_WRONG_STATUS: application % 상태 % 에서는 보고서를 만들 수 없습니다', NEW.application_id, st;
  END IF;
  SELECT application_id, corpus_version INTO sapp, sv FROM interview_session WHERE session_id = NEW.interview_session_id;
  IF sapp IS DISTINCT FROM NEW.application_id THEN
    RAISE EXCEPTION 'REPORT_OTHER_SESSION: 화상 세션 % 은 application % 의 것이 아닙니다', NEW.interview_session_id, NEW.application_id;
  END IF;
  IF NEW.corpus_version IS DISTINCT FROM sv THEN
    RAISE EXCEPTION 'EVIDENCE_OTHER_VERSION: 보고서 판 % ≠ 화상 세션 판 %', NEW.corpus_version, sv;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER final_report_guard BEFORE INSERT OR UPDATE OR DELETE ON final_report
  FOR EACH ROW EXECUTE FUNCTION guard_final_report();

-- 근거: 그 지원 건의 기록만 (V2를 DB에서도). 넣은 뒤 고치지 않음
CREATE FUNCTION guard_final_report_ref() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE app bigint; isess bigint; ok boolean;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'REPORT_IMMUTABLE: 보고서 근거는 고치거나 지우지 않습니다';
  END IF;
  SELECT application_id, interview_session_id INTO app, isess FROM final_report WHERE report_id = NEW.report_id;
  ok := CASE NEW.src
    WHEN 'turn' THEN NEW.ref_id ~ '^[0-9]+$' AND EXISTS (
         SELECT 1 FROM interview_turn WHERE session_id = isess AND item = NEW.ref_id::int)
    WHEN 'coding' THEN NEW.ref_id IN ('1','2','3') AND EXISTS (
         SELECT 1 FROM coding_attempt t JOIN coding_session s USING (session_id)
          WHERE s.application_id = app AND t.slot = NEW.ref_id::smallint)
    WHEN 'screening' THEN EXISTS (
         SELECT 1 FROM screening_labels l JOIN screening_evaluations e USING (evaluation_id)
          WHERE e.application_id = app AND l.requirement_id = NEW.ref_id)
    WHEN 'resume' THEN NEW.ref_id ~ '^[0-9]+$' AND EXISTS (
         SELECT 1 FROM resume_text_units WHERE application_id = app AND unit_id = NEW.ref_id::bigint)
  END;
  IF NOT coalesce(ok, false) THEN
    RAISE EXCEPTION 'REPORT_REF_SCOPE: % % 은 application % 의 기록이 아닙니다', NEW.src, NEW.ref_id, app;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER final_report_ref_guard BEFORE INSERT OR UPDATE OR DELETE ON final_report_ref
  FOR EACH ROW EXECUTE FUNCTION guard_final_report_ref();

-- 최종 결정: report_ready에서만, 그 지원 건 보고서가 있어야 (0024 함수 바꿈)
CREATE OR REPLACE FUNCTION guard_final_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'DECISION_APPEND_ONLY: 최종 결정 기록은 고치거나 지우지 않습니다 (새 결정을 넣으세요)';
  END IF;
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st <> 'report_ready' THEN
    RAISE EXCEPTION 'DECISION_WRONG_STATUS: application % 상태 % 에는 최종 결정을 넣을 수 없습니다', NEW.application_id, st;
  END IF;
  IF NEW.report_id IS NULL OR NOT EXISTS (SELECT 1 FROM final_report
       WHERE report_id = NEW.report_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_STALE_REPORT: 보고서 % 은 application % 의 보고서가 아닙니다', NEW.report_id, NEW.application_id;
  END IF;
  IF NEW.interview_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM interview_session
       WHERE session_id = NEW.interview_session_id AND application_id = NEW.application_id)
     OR NEW.coding_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM coding_session
       WHERE session_id = NEW.coding_session_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_OTHER_SESSION: 참고한 세션이 application % 의 것이 아닙니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;

-- 감정 문항: 동의·켜짐·완료된 세션만, top_axes는 축 키
CREATE FUNCTION guard_interview_affect() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER interview_affect_guard BEFORE INSERT OR UPDATE ON interview_affect
  FOR EACH ROW EXECUTE FUNCTION guard_interview_affect();

-- 동의를 나중에 끄면 문항 값을 먼저 지워야 함
CREATE FUNCTION guard_affect_run() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status <> 'done' AND EXISTS (SELECT 1 FROM interview_affect WHERE session_id = NEW.session_id) THEN
    RAISE EXCEPTION 'AFFECT_NOT_ALLOWED: 세션 % 의 감정 값을 먼저 지우세요 (상태 %)', NEW.session_id, NEW.status;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER interview_affect_run_guard BEFORE UPDATE ON interview_affect_run
  FOR EACH ROW EXECUTE FUNCTION guard_affect_run();

-- 상태 전이: report_ready는 보고서가 있어야 (0024 함수 + 이 조건)
CREATE OR REPLACE FUNCTION guard_status_transition() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d text; need text;
BEGIN
  IF NEW.status = OLD.status THEN
    RETURN NEW;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM status_transitions WHERE from_status = OLD.status AND to_status = NEW.status) THEN
    RAISE EXCEPTION 'STATUS_TRANSITION: application % 은 % → % 로 바꿀 수 없습니다', NEW.application_id, OLD.status, NEW.status;
  END IF;
  IF NEW.status IN ('screen_passed', 'screen_rejected') THEN
    SELECT decision INTO d FROM v_latest_decision WHERE application_id = NEW.application_id;
    need := CASE NEW.status WHEN 'screen_passed' THEN 'pass' ELSE 'reject' END;
    IF d IS DISTINCT FROM need THEN
      RAISE EXCEPTION 'STATUS_NEEDS_DECISION: % 은 담당관 결정(최근 결정 %)이 있어야 합니다', NEW.status, coalesce(d, '없음');
    END IF;
  END IF;
  IF NEW.status = 'report_ready' AND NOT EXISTS (
       SELECT 1 FROM final_report WHERE application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'STATUS_NEEDS_REPORT: 종합 보고서가 없습니다';
  END IF;
  IF NEW.status IN ('final_pass', 'final_fail') THEN
    SELECT decision INTO d FROM v_latest_final_decision WHERE application_id = NEW.application_id;
    need := CASE NEW.status WHEN 'final_pass' THEN 'pass' ELSE 'reject' END;
    IF d IS DISTINCT FROM need THEN
      RAISE EXCEPTION 'STATUS_NEEDS_DECISION: % 은 담당관 최종 결정(최근 결정 %)이 있어야 합니다', NEW.status, coalesce(d, '없음');
    END IF;
  END IF;
  IF NEW.status = 'scheduled' AND NOT EXISTS (
       SELECT 1 FROM schedules WHERE application_id = NEW.application_id AND kind = 'coding') THEN
    RAISE EXCEPTION 'STATUS_NEEDS_SCHEDULE: 코딩 테스트 일정이 없습니다';
  END IF;
  IF OLD.status = 'scheduled' AND NEW.status = 'coding_waiting' AND EXISTS (
       SELECT 1 FROM schedules WHERE application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'STATUS_SCHEDULE_LEFT: 일정을 먼저 지우세요 (취소 이력이 남음)';
  END IF;
  RETURN NEW;
END $$;

-- 합격 후 단계 가드: report_ready도 1차 합격 뒤 상태
CREATE OR REPLACE FUNCTION guard_post_pass_unit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.phase = 'post_pass' AND NOT EXISTS (
       SELECT 1 FROM applications a JOIN v_latest_decision d USING (application_id)
       WHERE a.application_id = NEW.application_id AND d.decision = 'pass'
         AND a.status IN ('screen_passed','coding_waiting','scheduled','coding','interview','report_ready','final_pass','final_fail')) THEN
    RAISE EXCEPTION 'POST_PASS_BEFORE_PASS: application % 은 1차 합격(담당관 결정) 전입니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;

COMMENT ON VIEW v_final_report_display IS '종합 보고서 화면. AI 추천(참고) = S3 결론, 점수는 원 표에서 읽음, 감정 칸 없음(참고 칸은 v_interview_affect_avg)';
COMMENT ON VIEW v_final_compare IS '공고별 지원자 비교. 코딩 3번 점수·tech_score 따로, 합산 칸 없음(D6)';
COMMENT ON TABLE interview_affect IS '감정 참고 수치. 채점·판정·AI 추천·judge 입력에 쓰지 않음(D12). 외부 API·MCP·LangSmith로 내보내지 않음';
