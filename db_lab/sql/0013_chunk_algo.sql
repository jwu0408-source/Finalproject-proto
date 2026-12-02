-- 11-08 계정주 결정 (①): 단위 코드 설명서(14, 1106e~)의 섹션 META algo를 청크 칸으로 받는다
--   예: algo=구현/시뮬레이션, DFS/BFS, 최단 경로(다익스트라) … (18유형)
--   쓰는 곳: 코딩 3번 critic (B안: 틀린 문제 유형과 Top 3 단위 코드 유형이 겹치는지)
--   값 목록은 문서 세션이 정한다. DB는 문서 값을 그대로 저장한다 (변환·목록 CHECK 없음).
ALTER TABLE doc_chunks ADD COLUMN algo text;
CREATE INDEX doc_chunks_algo ON doc_chunks (algo) WHERE algo IS NOT NULL;

-- 검색 뷰 끝에 칸을 덧붙인다 (기존 칸 순서 그대로)
CREATE OR REPLACE VIEW v_search_chunks AS
SELECT c.chunk_id, c.doc_id, d.doc_type, d.tier, d.stages, d.disclosure, d.status,
       c.sec, c.heading, c.topic, c.dept, c.level, c.ct_band, c.related, c.forbid,
       c.chunk_text, c.embed_text, c.embedding, c.embed_model,
       needs_onprem(d.tier) AS onprem, d.paired_doc, c.algo
FROM doc_chunks c JOIN company_docs d USING (doc_id)
WHERE d.is_active;
