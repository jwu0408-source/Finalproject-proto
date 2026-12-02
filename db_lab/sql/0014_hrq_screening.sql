-- 11-08 계정주 결정 「1차 서류 평가 재설계」 (R1·R3·R6·R7·R9), 이력서 세션 요청 11-08 12:00, 코퍼스 1106i
-- 1) 결론 칸: recommend / not_recommend / hold, NULL = LLM·검사 실패. hold면 이유 필수. 점수 칸 없음.
-- 2) 요건 뷰 출처 JD 체크리스트 → 공고의 HRQ 요건 항목(## HRQ-…-R<n>). 옛 뷰는 이름을 바꿔 보관.
-- 3) 짝: resume_vs_hrq·strength_vs_jdcheck 새로, tech_vs_hrq_req 대상 → HRQ, tech_vs_incident 질의 확장,
--        dept_scan_*·1차 motivation_vs_* 비활성(status='inactive', 지우지 않음).
-- 4) 근거 범위 트리거: '<hrq>' = 공고의 hrq_doc.
-- 5) resume_similarity.rrf_score (하이브리드 BM25+벡터 값, 상세 보기용, NULL 허용).

-- ─── 1. 결론 ─────────────────────────────────────────────────
ALTER TABLE screening_evaluations
  ADD COLUMN conclusion text CHECK (conclusion IN ('recommend','not_recommend','hold')),
  ADD COLUMN conclusion_reason text;
ALTER TABLE screening_evaluations ADD CONSTRAINT screening_evaluations_hold_reason
  CHECK (conclusion IS DISTINCT FROM 'hold' OR nullif(btrim(conclusion_reason), '') IS NOT NULL);

-- ─── 2. 요건 뷰 ──────────────────────────────────────────────
-- 옛 정의(JD 체크리스트, 0008)는 이름만 바꿔 둔다. ① 기술 강점 요약이 읽을 수 있다.
ALTER VIEW v_posting_requirements RENAME TO v_posting_jdc_requirements;

-- 요건 항목 = 공고 hrq_doc 안에서 헤딩 첫 낱말이 '<hrq_doc>-R<n>'인 섹션(sec는 s5~, ID는 헤딩에 있음).
-- 옛 s2([대체됨] 문단)는 헤딩 첫 낱말이 문서 ID라 빠진다. 레벨 규칙은 0008 그대로.
CREATE VIEW v_posting_requirements AS
WITH items AS (
  SELECT p.posting_code, p.job_family, p.career_level, c.chunk_id, c.doc_id,
         split_part(c.heading, ' ', 1) AS requirement_id, c.heading, c.level,
         substring(c.chunk_text FROM '구분:\s*(필수|우대)') AS gubun
  FROM job_postings p
  JOIN v_search_chunks c ON c.doc_id = p.hrq_doc
  WHERE split_part(c.heading, ' ', 1) ~ ('^' || p.hrq_doc || '-R[0-9]+$')
)
SELECT posting_code, job_family, career_level, chunk_id, doc_id, requirement_id, heading,
       CASE gubun WHEN '필수' THEN 'required' ELSE 'preferred' END AS kind
FROM items
WHERE career_level = ANY (level)
  AND (gubun = '필수' OR (career_level = '시니어' AND gubun = '우대'));

-- ─── 3. 짝 ───────────────────────────────────────────────────
ALTER TABLE retrieval_pairs DROP CONSTRAINT retrieval_pairs_status_check;
ALTER TABLE retrieval_pairs ADD CONSTRAINT retrieval_pairs_status_check
  CHECK (status IN ('confirmed','proposed','inactive'));

-- '<hrq>' = 공고의 hrq_doc (트리거·이력서 retrieve.py가 치환)
-- B8 요건 → 이력서: 요건이 HRQ 항목이 되었으므로 대상도 HRQ (이름이 이제 뜻과 맞음)
UPDATE retrieval_pairs SET target_doc_ids = '{<hrq>}' WHERE query_kind = 'tech_vs_hrq_req';
-- ④ 장애 회고 공개판: 질의 칸 확장 (칸마다 검색 후 RRF, R5)
UPDATE retrieval_pairs SET source_fields = '{career_duty,skills,project,tech_experience}'
 WHERE query_kind = 'tech_vs_incident';
-- R7 비활성 (지우지 않음)
UPDATE retrieval_pairs SET status = 'inactive'
 WHERE query_kind IN ('dept_scan_project','dept_scan_incident','motivation_vs_jdcheck','motivation_vs_talent');

INSERT INTO retrieval_pairs
 (query_kind, source_fields, target_doc_types, target_tiers, target_stage, target_secs, target_doc_ids,
  filter_by, method, top_k, phase, status) VALUES
 -- ② 평가의 중심: 이력서 칸별 검색 → RRF, 대상 = 공고의 HRQ 문서
 ('resume_vs_hrq',       '{motivation,career_duty,skills,project}', '{criteria}', '{0}', '1차', NULL, '{<hrq>}',
  '{level}', 'hybrid', 5, 'screening', 'confirmed'),
 -- ① 기술 강점 요약: JD 역량 ID(JDC-…)를 남긴다 (C9 공통 키)
 ('strength_vs_jdcheck', '{career_duty,skills}', '{criteria}', '{0}', '1차', NULL, '{CRT-JDC-<dept>}',
  '{level}', 'hybrid', 5, 'screening', 'confirmed');

-- ─── 4. 근거 범위 트리거 ─────────────────────────────────────
CREATE OR REPLACE FUNCTION guard_evidence_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  p retrieval_pairs%ROWTYPE;
  c record;
  fam text;
  hrq text;
BEGIN
  IF NEW.chunk_id IS NULL THEN          -- '근거 없음' 행
    RETURN NEW;
  END IF;
  SELECT * INTO p FROM retrieval_pairs WHERE query_kind = NEW.query_kind;
  SELECT ch.doc_id, d.tier, d.doc_type, d.stages, ch.sec INTO c
    FROM doc_chunks ch JOIN company_docs d USING (doc_id) WHERE ch.chunk_id = NEW.chunk_id;
  SELECT jp.job_family, jp.hrq_doc INTO fam, hrq
    FROM applications a JOIN job_postings jp USING (posting_code) WHERE a.application_id = NEW.application_id;
  IF NOT (c.tier = ANY (p.target_tiers))
     OR NOT (c.doc_type = ANY (p.target_doc_types))
     OR NOT (p.target_stage = ANY (c.stages))
     OR (p.target_secs IS NOT NULL AND NOT (c.sec = ANY (p.target_secs)))
     OR (p.target_doc_ids IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM unnest(p.target_doc_ids) pat
            WHERE c.doc_id LIKE replace(replace(pat, '<dept>', fam), '<hrq>', coalesce(hrq, '')))) THEN
    RAISE EXCEPTION 'EVIDENCE_OUT_OF_SCOPE: % 은 % 짝의 대상이 아닙니다 (tier %, %, stages %)',
      NEW.chunk_id, NEW.query_kind, c.tier, c.doc_type, c.stages;
  END IF;
  RETURN NEW;
END $$;

-- ─── 5. 하이브리드 유사도 값 (B8 결과) ───────────────────────
ALTER TABLE resume_similarity ADD COLUMN rrf_score real;
