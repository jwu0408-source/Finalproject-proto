-- 11-06 18시 계정주 결정: 해결된 장애 회고(incident) = tier 3, 1차 기술수행 검색에 포함
--   문서 제작 세션이 INC를 3급체(고객·내부 이름·내부 ID 없음, disclosure=public, stages=1차|2차)로 다시 쓴다.
--   다시 쓴 판이 오기 전까지 지금 코퍼스(INC tier 2, 2차)도 들어가도록 incident는 tier 2·3을 허용한다(전환기).
--   tier 2 INC는 1차 근거로 들어갈 수 없다(company_docs_check7 + resume_evidence 트리거). 재작성본 적재 후 tier 3만으로 좁힌다.
ALTER TABLE company_docs DROP CONSTRAINT company_docs_check2;
ALTER TABLE company_docs ADD CONSTRAINT company_docs_tier3_types
    CHECK (tier <> 3 OR doc_type IN ('project','incident'));
ALTER TABLE company_docs DROP CONSTRAINT company_docs_check6;
ALTER TABLE company_docs ADD CONSTRAINT company_docs_open_issue_confidential
    CHECK (doc_type <> 'open_issue' OR tier IN (1,2));
ALTER TABLE company_docs ADD CONSTRAINT company_docs_incident_tier
    CHECK (doc_type <> 'incident' OR tier IN (2,3));

-- 1차 기술수행·문제해결 → PUB + PRJ-*-3 + INC(tier 3)
UPDATE retrieval_pairs SET target_doc_types = '{project,incident}' WHERE query_kind = 'tech_vs_project';
