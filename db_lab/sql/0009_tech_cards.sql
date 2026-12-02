-- 11-07 15:14 계정주 결정: 기술 카드(CRT-CARD, criteria, tier 0, stages 2차)
--   카드 섹션 META의 related에 JD 역량 ID(JDC-BE-03 등)를 여러 개 적는다.
--   질문의 역량 ID가 정해지면 검색 없이 키로 카드를 꺼낸다 (S2 evaluate만 읽음).
--   스키마 변경 없음 (related[]는 text). 조회 함수만 더한다. 카드가 없으면 0행 = '카드 없음'.
CREATE FUNCTION cards_for_jdc(jdc text)
RETURNS TABLE (chunk_id text, doc_id text, sec text, heading text, chunk_text text, related text[])
LANGUAGE sql STABLE AS $$
  SELECT c.chunk_id, c.doc_id, c.sec, c.heading, c.chunk_text, c.related
  FROM v_search_chunks c
  WHERE c.doc_type = 'criteria' AND c.tier = 0
    AND c.doc_id LIKE 'CRT-CARD%'
    AND jdc = ANY (c.related)
  ORDER BY c.doc_id, c.sec
$$;

-- 카드 related가 가리키는 JD 역량 ID가 실제로 있는지 (load_docs가 보고)
CREATE VIEW v_card_unknown_jdc AS
SELECT c.chunk_id, r.jdc
FROM v_search_chunks c, unnest(c.related) AS r(jdc)
WHERE c.doc_id LIKE 'CRT-CARD%'
  AND r.jdc LIKE 'JDC-%'
  AND NOT EXISTS (SELECT 1 FROM doc_chunks j WHERE j.doc_id LIKE 'CRT-JDC-%' AND j.sec = r.jdc);
