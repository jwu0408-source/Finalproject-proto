-- 0032 handoff: 1차 합격 뒤 화상 1·2번 입력 (OPEN-E2 (가), 계정주 2026-11-12 결정)
-- 아키텍처 §3 노드 7: 합격자만. '면접 확인 필요 목록'(화상 1번 먼저 씀) + 결핍 가치(화상 2번, 인재상 TAL-02 5개 중 하나) +
-- HyDE 가상 문서(검색용, 사실이 아님 = is_synthetic). 지원 건당 1행, 같은 키로 덮어쓴다(재시도·재개로 행이 늘지 않음).
-- 입사후포부·성격 요약은 resume_text_units(phase='post_pass')에 이미 있어 여기에 다시 두지 않는다.
-- handoff가 없거나 weak_value가 NULL이면 화상 2번은 대체 질문 + '결핍 가치 없음' 기록 (아키텍처 §11, FR-71·72).

CREATE TABLE handoff (
  application_id bigint PRIMARY KEY REFERENCES applications(application_id) ON DELETE CASCADE,
  check_in_list  jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(check_in_list) = 'array'),   -- 면접 확인 필요 목록 (1차 check_in_interview·'부족' 요건)
  weak_value     text CHECK (weak_value IN ('OWN','COL','INT','CUS','GRW')),     -- 결핍 가치 (TAL-02 가치 5개). 없으면 NULL
  weak_basis     text CHECK (weak_basis IN ('no_citation','lowest_coverage')),   -- 인용 못 한 가치 / 모두 인용 있음 → 커버리지 최저 (TRD 3.10)
  coverage       jsonb NOT NULL DEFAULT '{}'::jsonb,                             -- 가치별 커버리지·z (후보 순서용 참고. 판단 근거는 인용 검사)
  hyde_doc       text,                                                            -- 가상 문서. 인용 근거·사실로 쓰지 않음
  is_synthetic   boolean NOT NULL DEFAULT true CHECK (is_synthetic),             -- 항상 true (HyDE 가상 문서 표시)
  llm_model      text,
  prompt_version text,
  flags          text[] NOT NULL DEFAULT '{}',                                    -- 대체 경로·검사 기록 (예: hyde_failed)
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  CHECK ((weak_value IS NULL) = (weak_basis IS NULL))                             -- 가치와 근거는 함께
);
COMMENT ON TABLE handoff IS '1차 합격자의 화상 1·2번 입력 (0032). 합격 전 지원 건은 넣을 수 없다(HANDOFF_BEFORE_PASS)';

CREATE FUNCTION guard_handoff() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND NEW.application_id <> OLD.application_id THEN
    RAISE EXCEPTION 'HANDOFF_KEY_CHANGE: 지원 건은 바꾸지 않습니다';
  END IF;
  IF NOT EXISTS (
       SELECT 1 FROM applications a JOIN v_latest_decision d USING (application_id)
       WHERE a.application_id = NEW.application_id AND d.decision = 'pass'
         AND a.status IN ('screen_passed','coding_waiting','scheduled','invite_sent','coding','interview','report_ready',
                          'final_pass','final_fail','no_show')) THEN
    RAISE EXCEPTION 'HANDOFF_BEFORE_PASS: application % 은 1차 합격(담당관 결정) 전입니다', NEW.application_id;
  END IF;
  NEW.updated_at := now();
  RETURN NEW;
END $$;
CREATE TRIGGER handoff_guard BEFORE INSERT OR UPDATE ON handoff FOR EACH ROW EXECUTE FUNCTION guard_handoff();
