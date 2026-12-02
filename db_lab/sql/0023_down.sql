-- 0023 되돌리기: 새 topic을 쓰는 행이 있으면 CHECK 추가에서 멈춘다 (1106m 이하 판으로 다시 적재한 뒤 되돌릴 것)
ALTER TABLE company_docs DROP CONSTRAINT company_docs_topic_check;
ALTER TABLE company_docs ADD CONSTRAINT company_docs_topic_check CHECK (topic IN ('MED','DRN','TKT','COMMON'));
ALTER TABLE doc_chunks DROP CONSTRAINT doc_chunks_topic_check;
ALTER TABLE doc_chunks ADD CONSTRAINT doc_chunks_topic_check CHECK (topic IN ('MED','DRN','TKT','COMMON'));
ALTER TABLE job_postings DROP CONSTRAINT job_postings_topic_check;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_topic_check CHECK (topic IN ('MED','DRN','TKT','COMMON'));
