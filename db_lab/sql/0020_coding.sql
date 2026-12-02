-- 0020 코딩 테스트 저장 (11-10 코딩 세션 요청, 코딩 TRD 9장 rev 179 + 11-07·11-08 추가분)
-- 계정주 11-10: 연결 = coding_session + application_id FK / 선택지 a~e 모두 남김(jsonb 하나) / 초안 먼저 보고 결정
-- 계정주 11-10 11:1x: origin 수집 수정본 = 사람이 고침 collected / AI가 고침 ai_revised, 케이스 검사 = 채점 표본 100개(1000개는 생성기·시드로 재생성), 재응시 = 지금 1회(나중에 회차 칸으로 바꿀 수 있음)
-- 11-10 11:05 코딩 세션 확인 반영(v2): 3번 응시별 값 → coding_result, attempt.language NULL, 오답 kind minor·major·NULL, mode CHECK, critic·종합 요약 → 응시 단위(coding_result)
-- 원칙: 지원자 코드·코드 설명은 원본 글만(벡터 없음, CT-16·36). 문서는 doc_chunks 섹션 ID로만 가리킴.

-- ─── 0. 연결: 코딩 세션 ↔ 지원 건 ──────────────────────────────
CREATE TABLE coding_session (
  session_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL UNIQUE REFERENCES applications(application_id),   -- 지원 건당 1개 (재응시는 계정주 결정 뒤)
  graph_thread_id text UNIQUE,                    -- LangGraph thread (PostgresSaver)
  graph_version  text,                            -- A5: 재개 때 검사
  started_at     timestamptz,
  ended_at       timestamptz,
  CHECK (ended_at IS NULL OR started_at IS NOT NULL AND ended_at >= started_at)
);
-- 응시 안내·1회용 링크(11-08 17:12)는 a·b·c 결정 뒤 이 표 옆에 붙임

-- ─── 1. 문제 풀 (판본 행) ──────────────────────────────────────
CREATE TABLE coding_problem (
  problem_id     text NOT NULL,
  version        integer NOT NULL DEFAULT 1,
  slot           smallint NOT NULL CHECK (slot IN (1, 2, 3)),
  grade          text CHECK (grade IN ('L1','L2','L3','L4','L5')),   -- TRD 9장 'tier', coding_lab 'level'. 문서 tier와 헷갈려 grade (코딩 세션 OK, TRD 9장에 표시)
  type           text NOT NULL REFERENCES algo_type(key),            -- 0016
  mode           text NOT NULL CHECK (mode IN ('stdin','func')),
  origin         text NOT NULL CHECK (origin IN ('collected','ai_written','ai_revised','ai_live')),
                 -- collected = 수집 문제를 사람이 고침 / ai_revised = 수집 원문을 AI 작성기가 고침 / ai_written = 유형 기반 AI 자체 작성 / ai_live = 3번 즉석 출제
  status         text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','validated','approved','retired')),
  statement      text NOT NULL,                  -- 수정 지문
  answer_java    text,
  answer_python  text,
  brute_force    text,                           -- 완전탐색
  generator      text, checker text, seed bigint,
  java_call      text, java_sig text,
  time_limit_ms  jsonb NOT NULL DEFAULT '{}',    -- 언어별 제한 시간 {"java":..,"python":..}
  prompt_version text,
  source_doc_ids text[] NOT NULL DEFAULT '{}',   -- 출처(수집 원문 등)
  rewrite_count  smallint NOT NULL DEFAULT 0 CHECK (rewrite_count BETWEEN 0 AND 2),   -- AI 작성기 재작성(최대 2회)
  validated_at   timestamptz,
  approved_by    text, approved_at timestamptz,
  created_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (problem_id, version),
  CHECK (status <> 'validated' OR validated_at IS NOT NULL),
  CHECK (status <> 'approved' OR (validated_at IS NOT NULL AND approved_by IS NOT NULL))
);
-- 3번 대체 문제(q3-L1~L5)는 여러 응시가 같은 행을 씀 → 응시별 값(related_doc_ids·s1_llm_calls·hyde_variant)은 coding_result
-- 시험에 쓰인 판본은 고치지 않음(NFR-CT-05): coding_attempt가 가리키면 UPDATE 거부(status → retired만 허용) — 트리거

-- 오답 코드: kills가 가리키는 ID라 표로 뺌 (TRD는 coding_problem 칸 — 확인 필요)
CREATE TABLE coding_wrong_code (
  problem_id text NOT NULL, version integer NOT NULL,
  wrong_id   text NOT NULL,                      -- coding_lab kills의 오답 순번('0','1','2')
  kind       text CHECK (kind IN ('minor','major')),   -- coding_lab 값: 사소한 실수 / 접근 오류 (CT-17). 3번 대체 문제 오답은 NULL
  language   text NOT NULL CHECK (language IN ('java','python')),
  code       text NOT NULL,
  PRIMARY KEY (problem_id, version, wrong_id),
  FOREIGN KEY (problem_id, version) REFERENCES coding_problem ON DELETE CASCADE
);
-- 1·2번은 문제마다 2개 이상(11-07) — validated로 바꿀 때 트리거로 검사

-- ─── 2. 테스트 케이스 ────────────────────────────────────────
CREATE TABLE coding_case (
  problem_id     text NOT NULL, version integer NOT NULL,
  case_no        integer NOT NULL,
  size_group     smallint NOT NULL CHECK (size_group BETWEEN 1 AND 5),   -- 5그룹 × 200
  input          text NOT NULL,
  expected       text NOT NULL,
  is_sample      boolean NOT NULL DEFAULT false,
  in_grading_set boolean NOT NULL DEFAULT false,                          -- 채점 표본(그룹별 20개). DB에는 표본만 두어도 됨(1000개는 생성기·시드로 재생성)
  kills          text[] NOT NULL DEFAULT '{}',                            -- 걸러낸 오답 wrong_id
  PRIMARY KEY (problem_id, version, case_no),
  FOREIGN KEY (problem_id, version) REFERENCES coding_problem ON DELETE CASCADE
);

-- ─── 3. 문항 배정 ────────────────────────────────────────────
CREATE TABLE coding_attempt (
  attempt_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  session_id      bigint NOT NULL REFERENCES coding_session ON DELETE CASCADE,
  slot            smallint NOT NULL CHECK (slot IN (1, 2, 3)),
  problem_id      text NOT NULL, version integer NOT NULL,
  language        text CHECK (language IN ('java','python')),   -- 배정 때 미정·응시 중 바뀜 → 기준은 coding_submission.language
  assigned_reason text,                          -- 등급 산식·유형 선택 이유
  started_at      timestamptz, ended_at timestamptz,
  UNIQUE (session_id, slot),
  FOREIGN KEY (problem_id, version) REFERENCES coding_problem
);
-- 배정 문제는 approved(1·2번·3번 대체) 또는 ai_live(3번 즉석, 즉석 검증 통과)만 — 트리거

-- ─── 4. 제출 (모두) ──────────────────────────────────────────
CREATE TABLE coding_submission (
  submission_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  attempt_id     bigint NOT NULL REFERENCES coding_attempt ON DELETE CASCADE,
  submitted_at   timestamptz NOT NULL DEFAULT now(),
  language       text NOT NULL CHECK (language IN ('java','python')),
  code           text NOT NULL,                  -- 원본 글만, 벡터 없음
  note           text CHECK (char_length(note) <= 1500),   -- 지원자 코드 설명 (CT-36)
  note_suspect   boolean NOT NULL DEFAULT false, -- 평가 지시 의심 (CT-12)
  case_verdicts  jsonb NOT NULL,                 -- 케이스별 판정·시간
  group_scores   jsonb NOT NULL,
  partial_score  numeric(5,2) CHECK (partial_score BETWEEN 0 AND 100)
);

-- ─── 5. 리뷰·구조화 요약 ─────────────────────────────────────
CREATE TABLE coding_review (
  review_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  attempt_id     bigint NOT NULL UNIQUE REFERENCES coding_attempt ON DELETE CASCADE,
  rubric_opinions jsonb NOT NULL DEFAULT '{}',   -- 루브릭 항목별 의견·근거 줄
  summary        jsonb,                          -- 알고리즘·실패 그룹·약점 태그 (HyDE 입력, 화상 weakness_summary)
  quality_eval   jsonb,                          -- LLM 품질 평가
  explain_opinion text,                          -- 설명과 코드 일치 의견
  q3_status      text CHECK (q3_status IN ('done','q3_pending','q3_error')),
  -- 1·2·3번 문항별 리뷰. critic·종합 요약(weakness_summary)은 응시 단위라 coding_result
  llm_model text, prompt_version text,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- ─── 6. 결과 ─────────────────────────────────────────────────
CREATE TABLE coding_result (
  session_id      bigint PRIMARY KEY REFERENCES coding_session ON DELETE CASCADE,
  q1_partial      numeric(5,2), q2_partial numeric(5,2),
  q3_base_grade   text CHECK (q3_base_grade IN ('L1','L2','L3','L4','L5')),
  q3_grade        text CHECK (q3_grade IN ('L1','L2','L3','L4','L5')),   -- 상향 반영
  upgrade_reason  jsonb,                         -- 신호·LLM 설명
  q3_partial      numeric(5,2), q3_scaled numeric(5,2),
  score_table_version text,
  fallback_flags  text[] NOT NULL DEFAULT '{}',  -- 3번 대체 문제 사용 등
  -- 3번 준비(S1) 응시별 값 (v2: coding_problem에서 옮김)
  related_doc_ids text[] NOT NULL DEFAULT '{}',  -- 출제에 넣은 tier 3 문서 ID (트리거로 tier 3 검사)
  s1_llm_calls   smallint CHECK (s1_llm_calls BETWEEN 0 AND 6),   -- 3번 준비 단계 호출만(마무리 3번 리뷰 제외), 상한 6
  hyde_variant   text,                           -- 지금 'D2'
  -- critic (응시 단위, B안)
  critic_ran     boolean, critic_reason text,
  critic_overlap_types text[],                   -- 겹친 유형 키 (algo_type 키, 트리거 검사)
  critic_wrong_types   text[],                   -- 틀린 문제 유형 키
  unit_code_gap_types  text[],                   -- '단위 코드 보강 필요 유형'
  critic_compare jsonb,                          -- 확정 설정 1개 + 비교용 네 조합
  no_doc_evidence boolean NOT NULL DEFAULT false, -- '문서 근거 없음'
  -- 화상 세션이 읽는 곳
  weakness_summary jsonb,                        -- 1·2·3번 요약 합본 (화상 3번, 대체 규칙 RAG TRD 12.1 C)
  interview_band text,                           -- 면접 난이도 밴드
  s1_trace        jsonb,                         -- 계정주 11-10 a~e: HyDE 본문·질의 원문·필요 유형·Top 3 상세(순위·RRF)·출제 시도·검증 실패·LLM 호출·S1 단계
  created_at      timestamptz NOT NULL DEFAULT now()
);


-- ═══ 검사 (트리거) ═══════════════════════════════════════════

-- 시험에 쓰인 판본은 고치지 않음(NFR-CT-05). status → retired만 허용. 케이스·오답도 잠금.
CREATE FUNCTION coding_problem_used(pid text, ver integer) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM coding_attempt WHERE problem_id = pid AND version = ver)
$$;

CREATE FUNCTION guard_coding_problem() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE nw int; ng int; bad int;
BEGIN
  IF coding_problem_used(OLD.problem_id, OLD.version)
     AND NOT (NEW.status = 'retired' AND (to_jsonb(NEW) - 'status') = (to_jsonb(OLD) - 'status')) THEN
    RAISE EXCEPTION 'PROBLEM_USED: % v% 은 시험에 쓰여 고칠 수 없습니다 (새 판본을 만들거나 retired만)', OLD.problem_id, OLD.version;
  END IF;
  -- 1·2번(수집·AI 작성): validated·approved로 올릴 때 오답 2개 이상, 채점 표본 100개(그룹별 20), 모든 오답이 표본에서 걸림
  IF NEW.status IN ('validated','approved') AND OLD.status NOT IN ('validated','approved') AND NEW.slot IN (1,2) THEN
    SELECT count(*) INTO nw FROM coding_wrong_code WHERE problem_id = NEW.problem_id AND version = NEW.version;
    IF nw < 2 THEN
      RAISE EXCEPTION 'PROBLEM_WRONG_CODES: % v% 오답 코드 %개 (2개 이상)', NEW.problem_id, NEW.version, nw;
    END IF;
    SELECT count(*) INTO ng FROM (
      SELECT size_group FROM coding_case WHERE problem_id = NEW.problem_id AND version = NEW.version AND in_grading_set
      GROUP BY size_group HAVING count(*) = 20) g;
    IF ng <> 5 OR (SELECT count(*) FROM coding_case WHERE problem_id = NEW.problem_id AND version = NEW.version AND in_grading_set) <> 100 THEN
      RAISE EXCEPTION 'PROBLEM_GRADING_SET: % v% 채점 표본은 5그룹 × 20 = 100개여야 합니다', NEW.problem_id, NEW.version;
    END IF;
    SELECT count(*) INTO bad FROM coding_wrong_code w
     WHERE w.problem_id = NEW.problem_id AND w.version = NEW.version
       AND NOT EXISTS (SELECT 1 FROM coding_case c WHERE c.problem_id = w.problem_id AND c.version = w.version
                         AND c.in_grading_set AND w.wrong_id = ANY (c.kills));
    IF bad > 0 THEN
      RAISE EXCEPTION 'PROBLEM_WRONG_NOT_KILLED: % v% 채점 표본에서 걸리지 않는 오답 %개', NEW.problem_id, NEW.version, bad;
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER coding_problem_guard BEFORE UPDATE ON coding_problem FOR EACH ROW EXECUTE FUNCTION guard_coding_problem();

CREATE FUNCTION guard_coding_problem_parts() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record := coalesce(NEW, OLD);
BEGIN
  IF coding_problem_used(r.problem_id, r.version) THEN
    RAISE EXCEPTION 'PROBLEM_USED: % v% 은 시험에 쓰여 케이스·오답을 바꿀 수 없습니다', r.problem_id, r.version;
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER coding_case_guard BEFORE INSERT OR UPDATE OR DELETE ON coding_case FOR EACH ROW EXECUTE FUNCTION guard_coding_problem_parts();
CREATE TRIGGER coding_wrong_code_guard BEFORE INSERT OR UPDATE OR DELETE ON coding_wrong_code FOR EACH ROW EXECUTE FUNCTION guard_coding_problem_parts();

-- 코딩 세션은 지원 건이 일정 확정·코딩 상태일 때만 (0017 상태 흐름. 응시 안내 결정 뒤 다시 맞춤)
CREATE FUNCTION guard_coding_session() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st NOT IN ('scheduled','coding') THEN
    RAISE EXCEPTION 'CODING_SESSION_STATUS: application % 상태 % 에서는 코딩 세션을 만들 수 없습니다', NEW.application_id, st;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER coding_session_guard BEFORE INSERT ON coding_session FOR EACH ROW EXECUTE FUNCTION guard_coding_session();

-- 배정: 슬롯이 맞고, approved(ai_live는 validated도)만, 1·2번 유형 겹침 없음
CREATE FUNCTION guard_coding_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p coding_problem%ROWTYPE; other_type text;
BEGIN
  SELECT * INTO p FROM coding_problem WHERE problem_id = NEW.problem_id AND version = NEW.version;
  IF p.slot <> NEW.slot THEN
    RAISE EXCEPTION 'ATTEMPT_SLOT: % 은 %번 문제인데 %번에 배정했습니다', p.problem_id, p.slot, NEW.slot;
  END IF;
  IF NOT (p.status = 'approved' OR (p.origin = 'ai_live' AND p.status = 'validated')) THEN
    RAISE EXCEPTION 'ATTEMPT_NOT_APPROVED: % v% (%·%) 은 배정할 수 없습니다', p.problem_id, p.version, p.origin, p.status;
  END IF;
  IF NEW.slot IN (1,2) THEN
    SELECT cp.type INTO other_type FROM coding_attempt a JOIN coding_problem cp USING (problem_id, version)
     WHERE a.session_id = NEW.session_id AND a.slot = 3 - NEW.slot;
    IF other_type = p.type THEN
      RAISE EXCEPTION 'ATTEMPT_SAME_TYPE: 1·2번 유형이 같습니다 (%)', p.type;
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER coding_attempt_guard BEFORE INSERT OR UPDATE OF problem_id, version, slot ON coding_attempt
  FOR EACH ROW EXECUTE FUNCTION guard_coding_attempt();

-- 결과: related는 tier 3 문서만, 유형 배열은 algo_type 키만
CREATE FUNCTION guard_coding_result() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE bad text[];
BEGIN
  SELECT array_agg(x) INTO bad FROM unnest(NEW.related_doc_ids) x
   WHERE NOT EXISTS (SELECT 1 FROM company_docs d WHERE d.doc_id = x AND d.tier = 3);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'RESULT_RELATED_TIER: tier 3 문서가 아닙니다 %', bad;
  END IF;
  SELECT array_agg(x) INTO bad FROM unnest(NEW.critic_overlap_types || NEW.critic_wrong_types || NEW.unit_code_gap_types) x
   WHERE NOT EXISTS (SELECT 1 FROM algo_type WHERE key = x);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'RESULT_ALGO_KEY: algo_type에 없는 유형 %', bad;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER coding_result_guard BEFORE INSERT OR UPDATE ON coding_result FOR EACH ROW EXECUTE FUNCTION guard_coding_result();
