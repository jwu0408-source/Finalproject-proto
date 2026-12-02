-- 11-08 코딩 세션 요청 1~3 (#10 18유형 이름표, critic B안 "틀린 문제 유형 ∩ Top 3 단위 코드 유형"): 유형 키 하나로 묶기
-- 1) algo_type 18행  2) grade_allowed_type (등급별 허용표 CT-01·CT-14, version = NFR-CT-09)
-- 3) algo_key_of(표기) = 키·표시 이름·별칭 → 키 (없으면 NULL). 로더는 NULL이면 멈춘다(추측 없음).
--    doc_chunks.algo = 키(FK). 13 JD '연결 알고리즘 유형' 칸 → v_jdc_algo.algo_keys (없음 = 빈 집합)
-- 코딩 문제 저장(요청 4)은 다음 판본.

CREATE TABLE algo_type (
  key     text PRIMARY KEY CHECK (key ~ '^[a-z]+$'),
  name    text NOT NULL UNIQUE,
  aliases text[] NOT NULL DEFAULT '{}'
);
INSERT INTO algo_type (key, name, aliases) VALUES
 ('impl',      '구현',        '{구현/시뮬레이션}'),
 ('bfsdfs',    'DFS / BFS',   '{DFS/BFS}'),
 ('brute',     '완전탐색',    '{}'),
 ('greedy',    '그리디',      '{}'),
 ('dp',        '동적 계획법', '{}'),
 ('bsearch',   '이진 탐색',   '{}'),
 ('twoptr',    '투 포인터',   '{투 포인터/슬라이딩 윈도우}'),
 ('heap',      '우선순위 큐', '{우선순위 큐/힙}'),
 ('hash',      '해시',        '{}'),
 ('shortest',  '최단 경로',   '{최단 경로(다익스트라)}'),
 ('unionfind', 'Union Find',  '{}'),
 ('sort',      '정렬',        '{}'),
 ('backtrack', '백트래킹',    '{}'),
 ('prefix',    '누적 합',     '{}'),
 ('topo',      '위상 정렬',   '{}'),
 ('tree',      '트리',        '{}'),
 ('bitmask',   '비트마스킹',  '{}'),
 ('string',    '문자열',      '{}');

-- 표기 하나가 두 키로 풀리면 안 된다 (이름·별칭이 겹치면 적재 때 모호)
CREATE FUNCTION algo_key_of(label text) RETURNS text LANGUAGE sql STABLE AS $$
  SELECT key FROM algo_type
   WHERE key = btrim(label) OR name = btrim(label) OR btrim(label) = ANY (aliases)
$$;

CREATE TABLE grade_allowed_type (
  version  integer NOT NULL,
  grade    text NOT NULL CHECK (grade IN ('L1','L2','L3','L4','L5')),
  algo_key text NOT NULL REFERENCES algo_type(key),
  PRIMARY KEY (version, grade, algo_key)
);
INSERT INTO grade_allowed_type (version, grade, algo_key)
SELECT 1, g, k FROM (VALUES
 ('L1', '{greedy,sort,prefix,twoptr,bfsdfs,hash,impl}'::text[]),
 ('L2', '{dp,bfsdfs,greedy,bsearch,twoptr,heap}'),
 ('L3', '{shortest,bfsdfs,dp,unionfind,bsearch,heap,backtrack}'),
 ('L4', '{topo,dp,shortest,unionfind,bitmask,tree}'),
 ('L5', '{bsearch,dp,tree,bitmask,shortest,string}')) v(g, ks), unnest(ks) k;

-- 이미 적재된 표시 이름(1106i)을 키로 바꾼 뒤 FK
UPDATE doc_chunks SET algo = algo_key_of(algo) WHERE algo IS NOT NULL AND algo_key_of(algo) IS NOT NULL;
ALTER TABLE doc_chunks ADD CONSTRAINT doc_chunks_algo_fkey FOREIGN KEY (algo) REFERENCES algo_type(key);

-- 13 JD 항목의 연결 알고리즘 유형 → 키 집합 (critic #9 비교용). unknown_labels가 있으면 로더가 멈춘다.
CREATE VIEW v_jdc_algo AS
WITH lab AS (
  SELECT c.chunk_id, btrim(t) AS label
  FROM doc_chunks c,
       LATERAL regexp_split_to_table(substring(c.chunk_text FROM '연결 알고리즘 유형:\s*([^\n]*)'), ',') t
  WHERE c.doc_id LIKE 'CRT-JDC-%'
)
SELECT c.chunk_id, c.doc_id, c.sec AS jdc_id,
       coalesce(array_agg(DISTINCT algo_key_of(l.label) ORDER BY algo_key_of(l.label))
                FILTER (WHERE algo_key_of(l.label) IS NOT NULL), '{}') AS algo_keys,
       coalesce(array_agg(l.label) FILTER (WHERE algo_key_of(l.label) IS NULL AND l.label <> '없음'), '{}') AS unknown_labels,
       bool_or(l.label IS NOT NULL) AS has_field
FROM doc_chunks c LEFT JOIN lab l USING (chunk_id)
WHERE c.doc_id LIKE 'CRT-JDC-%'
GROUP BY c.chunk_id, c.doc_id, c.sec;
