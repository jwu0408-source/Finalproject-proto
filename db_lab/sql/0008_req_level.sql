-- 11-07 13시 계정주 결정 A: 공고별 요건 뷰가 항목 META의 level도 본다
--   공고 구간(career_level)이 그 JD 항목의 대상 레벨(level[])에 있어야 요건으로 고른다.
--   그 위에 0007 규칙 그대로: 신입·주니어 = 필수, 시니어 = 필수 + 우대.
CREATE OR REPLACE VIEW v_posting_requirements AS
SELECT p.posting_code, p.job_family, p.career_level,
       c.chunk_id, c.doc_id, c.sec AS requirement_id, c.heading,
       CASE substring(c.chunk_text FROM '구분:\s*(필수|우대)') WHEN '필수' THEN 'required' ELSE 'preferred' END AS kind
FROM job_postings p
JOIN v_search_chunks c ON c.doc_id = 'CRT-JDC-' || p.job_family
WHERE p.career_level = ANY (c.level)
  AND (substring(c.chunk_text FROM '구분:\s*(필수|우대)') = '필수'
       OR (p.career_level = '시니어' AND substring(c.chunk_text FROM '구분:\s*(필수|우대)') = '우대'));
