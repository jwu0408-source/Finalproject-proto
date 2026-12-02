-- 0026 응시 안내·기한·불참·보관 + 평가 순위·예비 합격자·공고 평가 완료 (11-11)
-- 종합 TRD 세션 → DB 세션 12:36 계정주 결정 (메인 TRD 3.0 1차 행·3.1):
--   응시 기한 = 안내 발송 + 7일(1회용 링크 만료) · 코딩 → 화상은 한 접속에서 이어서, 날짜 지정 없음(schedules 사용 안 함)
--   기간 안 미응시 = no_show (장치 점검 3회 실패 뒤 기간이 끝나도 no_show) · 불합격·보류 안내 3일 · 보류 3일 · 보관 3일
--   남음: 미발송 표시(b)·재발송(c)·3일 보관 법적 확인(채용절차법 14~180일)
-- 종합 평가 세션 요청 「추천 조건·평가 목록·예비 합격자」 D17~D20 (1~6)
-- 계정주 12:3x: 같은 판에 · 모집 인원 칸 추가 · 기간 값은 설정 표 한 곳

-- ─── 1. 정책 값 (설정 표 한 곳, 단일 회사 1행) ───────────────────
CREATE TABLE hiring_policy (
  id            smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  invite_days   smallint NOT NULL DEFAULT 7 CHECK (invite_days >= 1),    -- 응시 기한(링크 만료) = 발송 + n일
  device_tries  smallint NOT NULL DEFAULT 3 CHECK (device_tries >= 1),   -- 장치 점검 최대 횟수
  notice_days   smallint NOT NULL DEFAULT 3 CHECK (notice_days >= 0),    -- 불합격·보류 안내 기한
  hold_days     smallint NOT NULL DEFAULT 3 CHECK (hold_days >= 0),      -- 보류 기간
  retain_days   smallint NOT NULL DEFAULT 3 CHECK (retain_days >= 0),    -- 불합격·불참 데이터 보관 (법적 확인 전, 값만 바꾸면 됨)
  gate_coding   numeric(5,2) NOT NULL DEFAULT 70 CHECK (gate_coding BETWEEN 0 AND 100),   -- D17 코딩 3번 점수 기준
  gate_tech     numeric(5,2) NOT NULL DEFAULT 70 CHECK (gate_tech BETWEEN 0 AND 100),     -- D17 화상 tech_score 기준
  preliminary_top smallint NOT NULL DEFAULT 5 CHECK (preliminary_top >= 1),               -- D19 예비 합격자 공고별 상위 n
  updated_by    text, updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO hiring_policy (id, updated_by) VALUES (1, 'migration 0026');

-- ─── 2. 상태: coding_waiting → invite_sent → coding → interview … , invite_sent → no_show ─────
ALTER TABLE applications DROP CONSTRAINT applications_status_check;
ALTER TABLE applications ADD CONSTRAINT applications_status_check CHECK (status IN (
  'submitted', 'screen_failed', 'screen_rejected', 'screen_passed', 'coding_waiting', 'scheduled', 'invite_sent',
  'coding', 'interview', 'report_ready', 'final_pass', 'final_fail', 'no_show', 'withdrawn'));

-- 일정(날짜 입력) 흐름은 사용 안 함: scheduled로 들어가는 전이와 scheduled → coding만 지움. 표·값은 남김(나가는 전이 유지)
DELETE FROM status_transitions WHERE (from_status, to_status) IN (('coding_waiting','scheduled'), ('scheduled','coding'));
INSERT INTO status_transitions VALUES
 ('coding_waiting', 'invite_sent', '담당관 응시 안내 발송 (1회용 링크)'),
 ('invite_sent',    'coding',      '지원자 접속, 코딩 시작 (기한 안)'),
 ('invite_sent',    'no_show',     '기한 안 미응시 (장치 점검 실패 포함)'),
 ('invite_sent',    'withdrawn',   '지원 철회');
COMMENT ON TABLE schedules IS '사용 안 함 (11-11 계정주: 코딩 → 화상 한 접속, 날짜 지정 없음). 0017·0018 기록 보관용으로만 남김';
COMMENT ON TABLE schedule_changes IS '사용 안 함 (11-11). schedules 변경 이력';

-- 보관 기한은 지원 건에 (1차 불합격은 화상 세션이 없음). interview_session.retain_until은 쓰지 않음
ALTER TABLE applications ADD COLUMN retain_until timestamptz;
COMMENT ON COLUMN interview_session.retain_until IS '사용 안 함 (0026): 보관 기한은 applications.retain_until';

-- ─── 3. 응시 안내 (1회용 링크) ───────────────────────────────
CREATE TABLE coding_invite (
  invite_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
  sent_by        text NOT NULL CHECK (btrim(sent_by) <> ''),   -- 담당관 (자동 발송 없음)
  sent_at        timestamptz NOT NULL DEFAULT now(),
  expires_at     timestamptz NOT NULL,                         -- 트리거: sent_at + hiring_policy.invite_days
  token_hash     text NOT NULL UNIQUE,                         -- 토큰 원문은 저장하지 않음
  used_at        timestamptz,                                  -- 지원자 첫 접속
  revoked_at     timestamptz,                                  -- 재발송(c, 미정) 때 이전 링크 무효
  CHECK (expires_at > sent_at),
  CHECK (used_at IS NULL OR used_at <= expires_at)
);
-- 살아 있는 링크는 지원 건당 1개
CREATE UNIQUE INDEX coding_invite_live ON coding_invite (application_id) WHERE revoked_at IS NULL;

-- 장치 점검 (최대 device_tries회)
CREATE TABLE device_check (
  invite_id  bigint NOT NULL REFERENCES coding_invite ON DELETE CASCADE,
  try_no     smallint NOT NULL CHECK (try_no >= 1),
  ok         boolean NOT NULL,
  detail     jsonb NOT NULL DEFAULT '{}',    -- 카메라·마이크·네트워크 결과 (점검 항목은 화면 정의서)
  checked_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (invite_id, try_no)
);

-- ─── 4. 안내 발송 기록 (불합격·보류 3일) ─────────────────────
CREATE TABLE applicant_notice (
  notice_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
  kind           text NOT NULL CHECK (kind IN ('reject','hold','pass','no_show')),
  stage          text NOT NULL CHECK (stage IN ('screening','final','coding')),
  sent_by        text NOT NULL CHECK (btrim(sent_by) <> ''),
  sent_at        timestamptz NOT NULL DEFAULT now()
);

-- ─── 5. 공고 모집 인원 (화면 표시용, 예비 5명 규칙에 안 씀) ──────────
ALTER TABLE job_postings ADD COLUMN headcount smallint CHECK (headcount >= 1);
ALTER TABLE job_postings ADD COLUMN headcount_note text;
-- 17번 부서인력요청서 s1 문장의 레벨별 인원. BE-TKT 신입 2명은 두 공고(JP-BE-02·03)가 나눔 → 나눔 미정이라 NULL
UPDATE job_postings p SET headcount = v.n, headcount_note = v.note FROM (VALUES
  ('JP-AI-01',   2, 'HRQ-AI-MED 주니어 2명'),
  ('JP-AI-02',   1, 'HRQ-AI-DRN 시니어 1명'),
  ('JP-BE-01',   2, 'HRQ-BE-TKT 주니어 2명'),
  ('JP-BE-02',   NULL::int, 'HRQ-BE-TKT 신입 2명을 JP-BE-03과 나눔 (나눔 미정)'),
  ('JP-BE-03',   NULL::int, 'HRQ-BE-TKT 신입 2명을 JP-BE-02와 나눔 (나눔 미정)'),
  ('JP-BE-04',   1, 'HRQ-BE-MED 시니어 1명'),
  ('JP-DATA-01', 1, 'HRQ-DATA-TKT 주니어 1명'),
  ('JP-EMB-01',  1, 'HRQ-EMB-DRN 시니어 1명'),
  ('JP-FE-01',   1, 'HRQ-FE-TKT 신입 1명')) AS v(code, n, note)
WHERE p.posting_code = v.code;

-- ─── 6. 최종 결정: 결정 당시 순위 사본 ───────────────────────
ALTER TABLE final_decisions ADD COLUMN rank_at_decision smallint;
ALTER TABLE final_decisions ADD COLUMN preliminary_at_decision boolean;

-- ═══ 뷰 ═══════════════════════════════════════════════════════

-- 평가 순위 (D18·D19, 저장하지 않음 = 항상 최신). 부서 = HRQ(팀·사업부) → 공고. 합산 칸 없음(D6)
-- gate_pass (D17): 코딩 3번 ≥ gate_coding 그리고 tech_score ≥ gate_tech. 점수 없음 = 미충족. LangGraph는 이 칸을 읽음
CREATE VIEW v_final_ranking AS
WITH base AS (
  SELECT p.hrq_doc, h.title AS dept_title, p.job_family, f.name AS job_family_name, p.topic,
         a.posting_code, p.title AS posting_title, p.headcount,
         r.application_id, a.candidate_id, a.status, r.report_id, r.conclusion, r.created_at AS report_at,
         cr.q3_scaled AS coding_q3_score, ir.tech_score,
         coalesce(cr.q3_scaled >= pol.gate_coding AND ir.tech_score >= pol.gate_tech, false) AS gate_pass,
         pol.preliminary_top
  FROM final_report r
  JOIN applications a USING (application_id)
  JOIN job_postings p USING (posting_code)
  JOIN job_families f ON f.code = p.job_family
  LEFT JOIN company_docs h ON h.doc_id = p.hrq_doc
  LEFT JOIN interview_result ir ON ir.session_id = r.interview_session_id
  LEFT JOIN coding_session cs ON cs.application_id = r.application_id
  LEFT JOIN coding_result cr ON cr.session_id = cs.session_id
  CROSS JOIN hiring_policy pol
), ranked AS (
  SELECT b.*,
         row_number() OVER (PARTITION BY posting_code
                            ORDER BY coding_q3_score DESC NULLS LAST, tech_score DESC NULLS LAST, report_at, application_id) AS rank_in_posting,
         CASE WHEN conclusion = 'recommend' THEN
              row_number() OVER (PARTITION BY posting_code, (conclusion = 'recommend')
                                 ORDER BY coding_q3_score DESC NULLS LAST, tech_score DESC NULLS LAST, report_at, application_id)
         END AS rank_in_recommend
  FROM base b
)
SELECT hrq_doc, dept_title, job_family, job_family_name, topic, posting_code, posting_title, headcount,
       application_id, candidate_id, status, report_id, conclusion,
       CASE conclusion WHEN 'recommend' THEN '추천' WHEN 'extra_interview' THEN '추가 면접'
                       WHEN 'not_recommend' THEN '비추천' ELSE '' END AS conclusion_display,
       coding_q3_score, tech_score, gate_pass, rank_in_posting::smallint AS rank_in_posting,
       coalesce(rank_in_recommend <= preliminary_top, false) AS preliminary,   -- 표시 라벨, 상태 아님 (D19)
       report_at
FROM ranked;

-- 공고 평가 완료 (D20): 응시 안내 이후 지원 건이 모두 끝난 상태. 앞 단계(안내 전)는 대상 아님
CREATE FUNCTION posting_eval_complete(p_posting text) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT NOT EXISTS (SELECT 1 FROM applications
                     WHERE posting_code = p_posting AND status IN ('invite_sent','coding','interview'))
$$;

CREATE VIEW v_posting_eval_status AS
SELECT p.posting_code, p.title, p.hrq_doc, p.headcount,
       count(*) FILTER (WHERE a.status IN ('invite_sent','coding','interview')) AS in_progress,
       count(*) FILTER (WHERE a.status = 'report_ready')                    AS report_ready,
       count(*) FILTER (WHERE a.status IN ('final_pass','final_fail'))      AS decided,
       count(*) FILTER (WHERE a.status = 'no_show')                         AS no_show,
       posting_eval_complete(p.posting_code)                                AS complete
FROM job_postings p LEFT JOIN applications a USING (posting_code)
GROUP BY p.posting_code, p.title, p.hrq_doc, p.headcount;

-- 처리 작업이 읽는 목록 (작업 자체는 코드, 매일 실행)
-- ① 기한 지난 응시 안내 → no_show 로 바꿀 대상
CREATE VIEW v_invite_expired AS
SELECT a.application_id, a.posting_code, i.invite_id, i.sent_at, i.expires_at,
       (SELECT count(*) FROM device_check d WHERE d.invite_id = i.invite_id AND NOT d.ok) AS device_failures
FROM applications a JOIN coding_invite i ON i.application_id = a.application_id AND i.revoked_at IS NULL
WHERE a.status = 'invite_sent' AND i.expires_at < now();

-- ② 보류 만료 (1차: submitted + 최근 결정 hold, 최종: report_ready + 최근 결정 hold). 만료 뒤 처리는 미정 → 목록만
CREATE VIEW v_hold_expired AS
SELECT d.application_id, 'screening'::text AS stage, d.decided_at, d.decided_at + make_interval(days => pol.hold_days) AS hold_until
FROM v_latest_decision d JOIN applications a USING (application_id) CROSS JOIN hiring_policy pol
WHERE d.decision = 'hold' AND a.status = 'submitted' AND d.decided_at + make_interval(days => pol.hold_days) < now()
UNION ALL
SELECT d.application_id, 'final', d.decided_at, d.decided_at + make_interval(days => pol.hold_days)
FROM v_latest_final_decision d JOIN applications a USING (application_id) CROSS JOIN hiring_policy pol
WHERE d.decision = 'hold' AND a.status = 'report_ready' AND d.decided_at + make_interval(days => pol.hold_days) < now();

-- ③ 안내해야 할 것 (불합격·보류·불참, 결정 뒤 notice_days 안). 보낸 기록이 결정 뒤에 있으면 빠짐
CREATE VIEW v_notice_due AS
WITH need AS (
  SELECT d.application_id, 'screening'::text AS stage, CASE d.decision WHEN 'reject' THEN 'reject' ELSE 'hold' END AS kind, d.decided_at AS since
  FROM v_latest_decision d JOIN applications a USING (application_id)
  WHERE (d.decision = 'reject' AND a.status = 'screen_rejected') OR (d.decision = 'hold' AND a.status = 'submitted')
  UNION ALL
  SELECT d.application_id, 'final', CASE d.decision WHEN 'reject' THEN 'reject' ELSE 'hold' END, d.decided_at
  FROM v_latest_final_decision d JOIN applications a USING (application_id)
  WHERE (d.decision = 'reject' AND a.status = 'final_fail') OR (d.decision = 'hold' AND a.status = 'report_ready')
  UNION ALL
  SELECT a.application_id, 'coding', 'no_show', i.expires_at          -- 불참 기준 시각 = 응시 기한
  FROM applications a JOIN coding_invite i ON i.application_id = a.application_id AND i.revoked_at IS NULL
  WHERE a.status = 'no_show'
)
SELECT n.*, n.since + make_interval(days => pol.notice_days) AS due_at,
       n.since + make_interval(days => pol.notice_days) < now() AS overdue
FROM need n CROSS JOIN hiring_policy pol
WHERE NOT EXISTS (SELECT 1 FROM applicant_notice x WHERE x.application_id = n.application_id
                    AND x.kind = n.kind AND x.stage = n.stage AND x.sent_at >= n.since);

-- ④ 보관 기한 지남 → 지원자 데이터 지우기 대상 (지우는 범위·방법은 코드, 법적 확인 뒤)
CREATE VIEW v_retention_due AS
SELECT application_id, posting_code, status, retain_until FROM applications
WHERE retain_until IS NOT NULL AND retain_until < now();

-- ═══ 검사 (트리거) ═══════════════════════════════════════════

-- 안내: 코딩 대기에서만 발송, 만료 = 발송 + invite_days
CREATE FUNCTION guard_coding_invite() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
    IF st NOT IN ('coding_waiting', 'invite_sent') THEN
      RAISE EXCEPTION 'INVITE_WRONG_STATUS: application % 상태 % 에서는 응시 안내를 보낼 수 없습니다', NEW.application_id, st;
    END IF;
    NEW.expires_at := NEW.sent_at + make_interval(days => (SELECT invite_days FROM hiring_policy));
  ELSIF NEW.expires_at IS DISTINCT FROM OLD.expires_at OR NEW.sent_at IS DISTINCT FROM OLD.sent_at
        OR NEW.token_hash IS DISTINCT FROM OLD.token_hash OR NEW.application_id IS DISTINCT FROM OLD.application_id THEN
    RAISE EXCEPTION 'INVITE_IMMUTABLE: 발송 시각·만료·토큰은 고치지 않습니다 (used_at·revoked_at만)';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER coding_invite_guard BEFORE INSERT OR UPDATE ON coding_invite FOR EACH ROW EXECUTE FUNCTION guard_coding_invite();

-- 장치 점검: 최대 device_tries회, 기한 안
CREATE FUNCTION guard_device_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ex timestamptz; rv timestamptz;
BEGIN
  IF NEW.try_no > (SELECT device_tries FROM hiring_policy) THEN
    RAISE EXCEPTION 'DEVICE_TRIES: 장치 점검은 %회까지입니다', (SELECT device_tries FROM hiring_policy);
  END IF;
  SELECT expires_at, revoked_at INTO ex, rv FROM coding_invite WHERE invite_id = NEW.invite_id;
  IF rv IS NOT NULL OR NEW.checked_at > ex THEN
    RAISE EXCEPTION 'INVITE_EXPIRED: 응시 링크 % 은 만료되었거나 무효입니다', NEW.invite_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER device_check_guard BEFORE INSERT ON device_check FOR EACH ROW EXECUTE FUNCTION guard_device_check();

-- 안내 기록은 쌓기만
CREATE FUNCTION guard_applicant_notice() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'NOTICE_APPEND_ONLY: 안내 기록은 고치거나 지우지 않습니다';
END $$;
CREATE TRIGGER applicant_notice_guard BEFORE UPDATE OR DELETE ON applicant_notice FOR EACH ROW EXECUTE FUNCTION guard_applicant_notice();

-- 코딩 세션: 안내 발송됨(기한 안, 살아 있는 링크)일 때 시작. coding은 같은 접속 이어서
CREATE OR REPLACE FUNCTION guard_coding_session() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM applications WHERE application_id = NEW.application_id;
  IF st NOT IN ('invite_sent','coding') THEN
    RAISE EXCEPTION 'CODING_SESSION_STATUS: application % 상태 % 에서는 코딩 세션을 만들 수 없습니다', NEW.application_id, st;
  END IF;
  IF st = 'invite_sent' AND NOT EXISTS (SELECT 1 FROM coding_invite WHERE application_id = NEW.application_id
                                          AND revoked_at IS NULL AND expires_at >= now()) THEN
    RAISE EXCEPTION 'INVITE_EXPIRED: application % 의 응시 링크가 만료되었거나 없습니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;

-- 상태 전이 (0025 함수 + 안내·불참·보관 기한)
CREATE OR REPLACE FUNCTION guard_status_transition() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d text; need text; ex timestamptz;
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
  IF NEW.status IN ('invite_sent', 'coding', 'no_show') AND OLD.status IN ('coding_waiting', 'invite_sent') THEN
    SELECT expires_at INTO ex FROM coding_invite WHERE application_id = NEW.application_id AND revoked_at IS NULL;
    IF ex IS NULL THEN
      RAISE EXCEPTION 'STATUS_NEEDS_INVITE: 살아 있는 응시 안내가 없습니다';
    END IF;
    IF NEW.status = 'coding' AND ex < now() THEN
      RAISE EXCEPTION 'INVITE_EXPIRED: 응시 기한(%)이 지났습니다', ex;
    END IF;
    IF NEW.status = 'no_show' AND ex >= now() THEN
      RAISE EXCEPTION 'NO_SHOW_BEFORE_DEADLINE: 응시 기한(%) 전에는 불참 처리할 수 없습니다', ex;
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
  -- 보관 기한: 불합격·불참이 되면 지금 + retain_days (최종 합격·철회는 정책 미정이라 비움)
  IF NEW.status IN ('screen_rejected', 'final_fail', 'no_show') THEN
    NEW.retain_until := now() + make_interval(days => (SELECT retain_days FROM hiring_policy));
  END IF;
  RETURN NEW;
END $$;

-- 최종 결정 (0025 함수 + 공고 평가 완료 D20 + 결정 당시 순위 사본)
CREATE OR REPLACE FUNCTION guard_final_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text; post text;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'DECISION_APPEND_ONLY: 최종 결정 기록은 고치거나 지우지 않습니다 (새 결정을 넣으세요)';
  END IF;
  SELECT status, posting_code INTO st, post FROM applications WHERE application_id = NEW.application_id;
  IF st <> 'report_ready' THEN
    RAISE EXCEPTION 'DECISION_WRONG_STATUS: application % 상태 % 에는 최종 결정을 넣을 수 없습니다', NEW.application_id, st;
  END IF;
  IF NEW.report_id IS NULL OR NOT EXISTS (SELECT 1 FROM final_report
       WHERE report_id = NEW.report_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_STALE_REPORT: 보고서 % 은 application % 의 보고서가 아닙니다', NEW.report_id, NEW.application_id;
  END IF;
  IF NOT posting_eval_complete(post) THEN
    RAISE EXCEPTION 'POSTING_EVAL_INCOMPLETE: 공고 % 에 아직 평가 중인 지원자가 있습니다', post;
  END IF;
  IF NEW.interview_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM interview_session
       WHERE session_id = NEW.interview_session_id AND application_id = NEW.application_id)
     OR NEW.coding_session_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM coding_session
       WHERE session_id = NEW.coding_session_id AND application_id = NEW.application_id) THEN
    RAISE EXCEPTION 'DECISION_OTHER_SESSION: 참고한 세션이 application % 의 것이 아닙니다', NEW.application_id;
  END IF;
  SELECT rank_in_posting, preliminary INTO NEW.rank_at_decision, NEW.preliminary_at_decision
    FROM v_final_ranking WHERE application_id = NEW.application_id;     -- 결정 당시 사본 (입력값은 덮어씀)
  RETURN NEW;
END $$;

-- 합격 후 단계 가드: invite_sent·no_show도 1차 합격 뒤 상태
CREATE OR REPLACE FUNCTION guard_post_pass_unit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.phase = 'post_pass' AND NOT EXISTS (
       SELECT 1 FROM applications a JOIN v_latest_decision d USING (application_id)
       WHERE a.application_id = NEW.application_id AND d.decision = 'pass'
         AND a.status IN ('screen_passed','coding_waiting','scheduled','invite_sent','coding','interview','report_ready',
                          'final_pass','final_fail','no_show')) THEN
    RAISE EXCEPTION 'POST_PASS_BEFORE_PASS: application % 은 1차 합격(담당관 결정) 전입니다', NEW.application_id;
  END IF;
  RETURN NEW;
END $$;

COMMENT ON VIEW v_final_ranking IS '평가 목록 (D18): 부서(HRQ) → 공고, 코딩 3번 ↓ → tech_score ↓ → 보고서 시각 ↑. preliminary = recommend 중 상위 n (표시 라벨). gate_pass = D17 점수 기준. 합산 없음';
COMMENT ON TABLE hiring_policy IS '기간·기준 값 한 곳 (단일 회사 1행). 보관 3일은 채용절차법 확인 전 값';
