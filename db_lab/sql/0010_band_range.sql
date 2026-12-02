-- 11-07 15:36 계정주 결정 (A2 닫음): 공고 경력 범위 = 구간 범위 (결정 5)
--   신입 0~23 · 주니어 24~59 · 시니어 60~(상한 없음), 관련(IT) 경력 개월. 하드 필터(v_hard_filter)는 그대로.
UPDATE job_postings SET max_relevant_months = 23 WHERE posting_code = 'JP-BE-02';

ALTER TABLE job_postings DROP CONSTRAINT job_postings_band_matches_min;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_band_range CHECK (
  CASE career_level
    WHEN '신입'   THEN min_relevant_months BETWEEN 0 AND 23  AND max_relevant_months IS NOT NULL AND max_relevant_months <= 23
    WHEN '주니어' THEN min_relevant_months BETWEEN 24 AND 59 AND max_relevant_months IS NOT NULL AND max_relevant_months <= 59
    WHEN '시니어' THEN min_relevant_months >= 60
  END);
