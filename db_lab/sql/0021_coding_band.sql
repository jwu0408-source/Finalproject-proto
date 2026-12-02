-- 11-10 코딩 세션 요청 (코딩 TRD CT-37·rev 188): 면접 난이도 밴드 산출 기록, 3번 지문 ↔ Top 3 NLI 검사 기록
-- interview_band는 그대로 최종값(화상 세션이 읽는 형식 변경 없음). 아래는 산출 과정 기록.
ALTER TABLE coding_result
  ADD COLUMN band_source         text CHECK (band_source IN ('llm','rule')),   -- LLM 연산 실패 시 rule
  ADD COLUMN band_score          numeric(5,2) CHECK (band_score BETWEEN 0 AND 100),
  ADD COLUMN band_items          jsonb,                                         -- 항목별 점수·합계
  ADD COLUMN band_reason         text,
  ADD COLUMN rule_band           text CHECK (rule_band IN ('상','중','하')),    -- 비교용 규칙값(기존 interview_band 규칙)
  ADD COLUMN band_model          text,
  ADD COLUMN band_prompt_version text,
  ADD COLUMN nli_check           jsonb;                                         -- 3번 지문 ↔ Top 3 문서별 모순 여부·점수·출처(섹션 ID)·요구사항 줄 (기록만)
