-- 11-07 15:52 계정주 결정 (A4 닫음): career_vs_project 짝은 채택하지 않는다.
--   경력 담당업무는 이미 dept_scan_project·dept_scan_incident의 질의로 쓰이고, 대상(project tier 3)도 같아 겹친다.
--   행을 지운다: 이력서 세션 retrieve.py는 include_proposed=True면 status와 관계없이 짝을 돌리므로
--   상태 값만 바꾸면 다시 실행될 수 있다. DB TRD 검색 짝 표에는 [미채택 11-07]로 남긴다.
DELETE FROM resume_evidence   WHERE query_kind = 'career_vs_project';
DELETE FROM resume_similarity WHERE query_kind = 'career_vs_project';
DELETE FROM retrieval_pairs   WHERE query_kind = 'career_vs_project';
