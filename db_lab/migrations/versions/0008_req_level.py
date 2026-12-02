"""공고별 요건 뷰에 레벨 조건 (공고 구간 ∈ JD 항목 level)

Revision ID: 0008
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

DOWN = """
CREATE OR REPLACE VIEW v_posting_requirements AS
SELECT p.posting_code, p.job_family, p.career_level,
       c.chunk_id, c.doc_id, c.sec AS requirement_id, c.heading,
       CASE substring(c.chunk_text FROM '구분:\\s*(필수|우대)') WHEN '필수' THEN 'required' ELSE 'preferred' END AS kind
FROM job_postings p
JOIN v_search_chunks c ON c.doc_id = 'CRT-JDC-' || p.job_family
WHERE substring(c.chunk_text FROM '구분:\\s*(필수|우대)') = '필수'
   OR (p.career_level = '시니어' AND substring(c.chunk_text FROM '구분:\\s*(필수|우대)') = '우대');
"""


def upgrade() -> None:
    from pathlib import Path
    op.execute((Path(__file__).resolve().parents[2] / "sql" / "0008_req_level.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute(DOWN)
