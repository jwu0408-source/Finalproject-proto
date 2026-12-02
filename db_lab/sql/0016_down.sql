DROP VIEW v_jdc_algo;
ALTER TABLE doc_chunks DROP CONSTRAINT doc_chunks_algo_fkey;
UPDATE doc_chunks c SET algo = a.name FROM algo_type a WHERE c.algo = a.key;   -- 키 → 표시 이름 (1106i 값과 다를 수 있음, 다시 적재 권장)
DROP TABLE grade_allowed_type;
DROP FUNCTION algo_key_of(text);
DROP TABLE algo_type;
