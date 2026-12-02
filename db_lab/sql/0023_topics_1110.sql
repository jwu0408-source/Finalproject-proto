-- 11-10 코퍼스 1110a(문서 세션): 새 제품 topic PAY·FAC·CSB. topic CHECK 3곳을 넓힌다 (값 변환 없음)
ALTER TABLE company_docs DROP CONSTRAINT company_docs_topic_check;
ALTER TABLE company_docs ADD CONSTRAINT company_docs_topic_check
  CHECK (topic IN ('MED','DRN','TKT','PAY','FAC','CSB','COMMON'));
ALTER TABLE doc_chunks DROP CONSTRAINT doc_chunks_topic_check;
ALTER TABLE doc_chunks ADD CONSTRAINT doc_chunks_topic_check
  CHECK (topic IN ('MED','DRN','TKT','PAY','FAC','CSB','COMMON'));
ALTER TABLE job_postings DROP CONSTRAINT job_postings_topic_check;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_topic_check
  CHECK (topic IN ('MED','DRN','TKT','PAY','FAC','CSB','COMMON'));
