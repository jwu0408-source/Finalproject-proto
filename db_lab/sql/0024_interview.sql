-- 0024 화상 면접 저장 (11-10 실험실 세션 요청, rag_lab 1109k)
-- 11-10 14:31 실험실 확인 반영: 경로 검사는 tier 1·2 근거만, 근거 역할 + card·talent, 깊이 규칙, item ≥ 1, 중단 문항 answer NULL
-- 계정주 11-10 13:5x: 판 관리(0022) 먼저 · 최종 선발은 1차처럼 따로 쌓기만 · 초안 먼저 보고 결정
--   "jsonb로 적은 칸은 실험 중 바뀌는 값이라 칸으로 펼치지 않는다" · "5절(안 정해진 것)은 칸만 비워 둔다"
-- 근거는 (판, 청크) → chunk_versions (0022). 지원자 답변·리포트는 개인정보.

-- ─── 1. 세션 ─────────────────────────────────────────────────
CREATE TABLE interview_session (
  session_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL UNIQUE REFERENCES applications(application_id),   -- 지금 1회 (재면접 회차는 5절)
  thread_id      text UNIQUE,                       -- PostgresSaver 체크포인트 키
  graph_version  text NOT NULL,                     -- 예 1109k. 다른 판 체크포인트로 이어가기 금지(코드 검사)
  corpus_version text NOT NULL REFERENCES corpus_versions,
  start_band     text NOT NULL CHECK (start_band IN ('상','중','하')),
  band_source    text NOT NULL CHECK (band_source IN ('coding_result','default','override')),
  topic_order    text[] NOT NULL DEFAULT '{}',
  consent_api    boolean NOT NULL,                  -- 국외 전송 동의. false면 전부 온프레미스
  q1_source      text CHECK (q1_source IN ('handoff','resume')),
  status         text NOT NULL DEFAULT 'running' CHECK (status IN ('running','done','quit','error')),
  settings       jsonb NOT NULL DEFAULT '{}',       -- 가중치·기준값·LAB_* 사본 (실험 중 바뀜)
  started_at     timestamptz NOT NULL DEFAULT now(),
  ended_at       timestamptz,
  retain_until   date,                              -- 5절: 답변·리포트 보관 기간 (정책 미정, 비워 둠)
  CHECK (ended_at IS NULL OR ended_at >= started_at)
);
-- 5절 비워 둔 것: 재면접 회차(UNIQUE를 풀고 회차 칸), 불참·취소 상태, 코딩→화상 간격(schedules video 조건)

-- ─── 2. 문항 ─────────────────────────────────────────────────
CREATE TABLE interview_turn (
  session_id   bigint NOT NULL REFERENCES interview_session ON DELETE CASCADE,
  item         smallint NOT NULL CHECK (item >= 1),                -- 문항 수는 설정값
  kind         text NOT NULL CHECK (kind IN ('q1','q2','main','retry','f1','f2')),
  track        text NOT NULL CHECK (track IN ('tech','nontech')),
  topic        text,                               -- 제품 코드 (1110 이후 PAY·FAC·CSB 등도 받도록 CHECK 없음)
  band         text CHECK (band IN ('상','중','하')),          -- 실제로 쓴 문서 난이도
  band_wanted  text CHECK (band_wanted IN ('상','중','하')),
  depth        smallint,
  retry_of     smallint,                           -- 다시 물은 문항 item (main·f1)
  retry_reason text CHECK (retry_reason IN ('low','off_target')),
  retry_mode   text CHECK (retry_mode IN ('lower_band')),
  question     text NOT NULL,
  answer       text,                               -- 개인정보
  answer_status text CHECK (answer_status IN ('ok','silent','nostt','timeout','quit')),
  min_tier     smallint NOT NULL CHECK (min_tier BETWEEN 0 AND 3),   -- 프롬프트에 들어간 최소 tier = 경로
  jdc_id       text,                               -- JD 역량 ID (본 질문 출력, 꼬리·재질문 이어받기)
  card_ids     text[] NOT NULL DEFAULT '{}',
  fallback     boolean NOT NULL DEFAULT false,
  checks       jsonb NOT NULL DEFAULT '{}',        -- 실험 중 바뀜
  meta         jsonb NOT NULL DEFAULT '{}',        -- 실험 중 바뀜
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (session_id, item),
  FOREIGN KEY (session_id, retry_of) REFERENCES interview_turn (session_id, item),
  CHECK (track = 'tech' OR (band IS NULL AND band_wanted IS NULL AND depth IS NULL)),   -- tech만 band·depth
  -- 깊이: main 0 · retry 0~1(꼬리 1의 off_target 재질문은 1) · f1 1 · f2 2, nontech NULL
  CHECK (track = 'nontech' OR (kind = 'main' AND depth = 0) OR (kind = 'retry' AND depth IN (0, 1))
         OR (kind = 'f1' AND depth = 1) OR (kind = 'f2' AND depth = 2)),
  CHECK ((kind = 'retry') = (retry_of IS NOT NULL AND retry_reason IS NOT NULL)),
  CHECK (kind IN ('q1','q2') = (track = 'nontech'))
);

-- 근거: 배열 대신 표 (판, 청크 FK를 걸고 tier 경로를 검사하려고). role = 질문 근거 / 꼬리 생성용 / 평가용
CREATE TABLE interview_evidence (
  session_id     bigint NOT NULL,
  item           smallint NOT NULL,
  role           text NOT NULL CHECK (role IN ('question','gen','eval','card','talent')),
  corpus_version text NOT NULL,
  chunk_id       text NOT NULL,
  ord            smallint NOT NULL DEFAULT 1,
  PRIMARY KEY (session_id, item, role, chunk_id),
  FOREIGN KEY (session_id, item) REFERENCES interview_turn ON DELETE CASCADE,
  FOREIGN KEY (corpus_version, chunk_id) REFERENCES chunk_versions
);
-- 같은 사건 1번(paired_doc) 규칙은 화상 코드가 보장

-- ─── 3. 문항 평가 (turn 1:1) ─────────────────────────────────
CREATE TABLE interview_eval (
  session_id   bigint NOT NULL,
  item         smallint NOT NULL,
  scores       jsonb,                              -- accuracy·applicability·depth·evidence (루브릭 바뀌면 키 바뀜)
  total        numeric(5,2) CHECK (total BETWEEN 0 AND 100),   -- tech만, nontech·실패는 NULL
  parse_error  boolean NOT NULL DEFAULT false,
  strength text, weakness text, comment text,
  good_quote   text, good_quote_valid boolean,
  card_signal_met boolean, card_signal_quote text, card_signal_reason text,
  ce_answer_relevance real,                        -- 참고, 채점에 안 씀
  opinion text, consistency text, follow_check text, -- 비기술(1·2번)
  evidence_quotes jsonb,
  eval_model text, eval_prompt_version text,
  PRIMARY KEY (session_id, item),
  FOREIGN KEY (session_id, item) REFERENCES interview_turn ON DELETE CASCADE,
  CHECK (card_signal_met IS NOT TRUE OR card_signal_quote IS NOT NULL)   -- 인용이 있어야 true (답변 안에 있는지는 코드)
);

-- ─── 4. 세션 결과 (1:1) ──────────────────────────────────────
CREATE TABLE interview_result (
  session_id     bigint PRIMARY KEY REFERENCES interview_session ON DELETE CASCADE,
  tech_score     numeric(5,2) CHECK (tech_score BETWEEN 0 AND 100),   -- 코드 계산
  tech_base      numeric(6,2), card_bonus numeric(6,2) NOT NULL DEFAULT 0, ref_sum numeric(8,2),
  score_rows     jsonb,                            -- 문항별 band·depth·V·q (실험 중 바뀜)
  tech_score_v1  numeric(5,2),                     -- 이전 방식, 비교 기간만
  report         jsonb,                            -- recommendation·요약·강점·우려·이유·다음 면접 초점 (개인정보)
  recommendation text CHECK (recommendation IN ('recommend','extra_interview','not_recommend')),   -- 합격 추천·추가 면접 필요·불합격 (AI 참고)
  final_route    text CHECK (final_route IN ('safe','min_tier')),
  report_model text, report_prompt_version text,
  created_at     timestamptz NOT NULL DEFAULT now()
);

-- ─── 5. 최종 선발 (담당관, 1차 screening_decisions와 같은 방식, 쌓기만) ────
CREATE TABLE final_decisions (
  decision_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
  decision       text NOT NULL CHECK (decision IN ('pass','reject','hold')),
  decided_by     text NOT NULL CHECK (btrim(decided_by) <> ''),
  decided_at     timestamptz NOT NULL DEFAULT now(),
  interview_session_id bigint REFERENCES interview_session,   -- 참고한 화상 결과
  coding_session_id    bigint REFERENCES coding_session,      -- 참고한 코딩 결과
  reason         text
);


-- ─── 6. LLM 호출 감사 ───────────────────────────────────────
CREATE TABLE interview_llm_call (
  call_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  session_id  bigint NOT NULL REFERENCES interview_session ON DELETE CASCADE,
  item        smallint,
  provider    text NOT NULL CHECK (provider IN ('anthropic','openai','ollama')),
  model       text NOT NULL,
  min_tier    smallint NOT NULL CHECK (min_tier BETWEEN 0 AND 3),
  purpose     text NOT NULL,                       -- gen:main · eval:f1 · final …
  input_tokens integer, output_tokens integer, latency_ms integer,
  retries     smallint NOT NULL DEFAULT 0,
  fail_reason text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
-- RAG-17: tier 1·2가 들어간 호출이 외부 API로 간 건 = 0 이어야 함
CREATE VIEW v_interview_confidential_external AS
SELECT * FROM interview_llm_call WHERE min_tier IN (1, 2) AND provider <> 'ollama';

-- ─── 7. 사후 맥락 평가 (선택, 채점에 안 씀) ─────────────────
CREATE TABLE interview_context_eval (
  session_id bigint NOT NULL, item smallint NOT NULL,
  model      text NOT NULL,
  score      real,
  weak_claims jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (session_id, item, model),
  FOREIGN KEY (session_id, item) REFERENCES interview_turn ON DELETE CASCADE
);

-- ─── 8. 화상 검색 짝 ─────────────────────────────────────────
-- 질의는 화상 코드가 조립(source_fields 비움). 대체 규칙·related 우선·같은 사건 1번·disclosure ≠ internal은 화상 코드.
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_phase_check;
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_phase_check CHECK (phase IN ('screening','post_pass','interview'));
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_filter_by_check;
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_filter_by_check CHECK (filter_by <@ ARRAY['dept','level','topic','ct_band']);
INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_types, target_tiers, target_stage, target_doc_ids, filter_by, method, top_k, phase, status) VALUES
 ('video_main',   '{}', '{project,incident}',                       '{3}', '2차', NULL,           '{topic,dept,ct_band}', 'hybrid',     3, 'interview', 'confirmed'),
 ('video_f1',     '{}', '{incident,open_issue,project,test_result}', '{2}', '2차', NULL,           '{topic,dept}',         'hybrid',     3, 'interview', 'confirmed'),
 ('video_f2',     '{}', '{research,project}',                        '{1}', '2차', NULL,           '{topic}',              'hybrid',     3, 'interview', 'confirmed'),
 ('video_card',   '{}', '{criteria}',                                '{0}', '2차', '{CRT-CARD-%}', '{}',                   'designated', 3, 'interview', 'confirmed'),
 ('video_talent', '{}', '{talent}',                                  '{0}', '2차', '{TAL-02}',     '{}',                   'designated', 5, 'interview', 'confirmed');

-- ═══ 검사 (트리거) ═══════════════════════════════════════════

-- 세션 생성: 지원 건이 coding(코딩 결과 확정 뒤)·interview일 때만
CREATE FUNCTION guard_interview_session() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st NOT IN ('coding','interview') THEN
    RAISE EXCEPTION 'INTERVIEW_SESSION_STATUS: application % 상태 % 에서는 화상 세션을 만들 수 없습니다', NEW.application_id, st;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER interview_session_guard BEFORE INSERT ON interview_session FOR EACH ROW EXECUTE FUNCTION guard_interview_session();

-- 근거: 세션과 같은 판, tier 1·2 근거가 있으면 문항 min_tier ≤ 그 tier (tier 0·3은 검사 안 함, 11-06 결정 11 라우팅과 같음)
CREATE FUNCTION guard_interview_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE sv text; mt smallint; ct smallint;
BEGIN
  SELECT s.corpus_version, t.min_tier INTO sv, mt
    FROM interview_turn t JOIN interview_session s USING (session_id)
   WHERE t.session_id = NEW.session_id AND t.item = NEW.item;
  IF NEW.corpus_version IS DISTINCT FROM sv THEN
    RAISE EXCEPTION 'EVIDENCE_OTHER_VERSION: 근거 판 % ≠ 세션 판 %', NEW.corpus_version, sv;
  END IF;
  SELECT tier INTO ct FROM chunk_versions WHERE corpus_version = NEW.corpus_version AND chunk_id = NEW.chunk_id;
  IF ct IN (1, 2) AND mt > ct THEN
    RAISE EXCEPTION 'EVIDENCE_ROUTE: % (tier %) 이 들어간 문항 %의 min_tier %는 % 이하여야 합니다', NEW.chunk_id, ct, NEW.item, mt, ct;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER interview_evidence_guard BEFORE INSERT OR UPDATE ON interview_evidence FOR EACH ROW EXECUTE FUNCTION guard_interview_evidence();

-- 문항 min_tier를 나중에 올려서 경로가 어긋나는 것도 막음
CREATE FUNCTION guard_interview_turn_route() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE bad text;
BEGIN
  SELECT e.chunk_id INTO bad FROM interview_evidence e JOIN chunk_versions v USING (corpus_version, chunk_id)
   WHERE e.session_id = NEW.session_id AND e.item = NEW.item AND v.tier IN (1, 2) AND NEW.min_tier > v.tier LIMIT 1;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'EVIDENCE_ROUTE: 문항 %의 min_tier %는 근거 % 의 tier보다 클 수 없습니다', NEW.item, NEW.min_tier, bad;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER interview_turn_route BEFORE UPDATE OF min_tier ON interview_turn FOR EACH ROW EXECUTE FUNCTION guard_interview_turn_route();

-- 최종 결정: 쌓기만, 지원 건 상태 interview일 때만, 참고한 세션은 그 지원 건 것만
CREATE FUNCTION guard_final_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'DECISION_APPEND_ONLY: 최종 결정 기록은 고치거나 지우지 않습니다 (새 결정을 넣으세요)';
  END IF;
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st <> 'interview' THEN
    RAISE EXCEPTION 'DECISION_WRONG_STATUS: application % 상태 % 에는 최종 결정을 넣을 수 없습니다', NEW.application_id, st;
  END IF;
  IF NEW.interview_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM interview_session
       WHERE session_id = NEW.interview_session_id AND application_id = NEW.application_id)
     OR NEW.coding_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM coding_session
       WHERE session_id = NEW.coding_session_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_OTHER_SESSION: 참고한 세션이 application % 의 것이 아닙니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER final_decisions_guard BEFORE INSERT OR UPDATE OR DELETE ON final_decisions
  FOR EACH ROW EXECUTE FUNCTION guard_final_decision();

CREATE VIEW v_latest_final_decision AS
SELECT DISTINCT ON (application_id) application_id, decision_id, decision, decided_by, decided_at,
       interview_session_id, coding_session_id, reason
FROM final_decisions ORDER BY application_id, decided_at DESC, decision_id DESC;

-- 상태 전이: interview → final_pass·final_fail은 최근 최종 결정 pass·reject가 있어야 함 (0017 함수 + 이 조건)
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
