"""단위 코드 알고리즘 유형 칸 doc_chunks.algo (14 META algo)

Revision ID: 0013
"""
from pathlib import Path
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parents[2] / "sql" / "0013_chunk_algo.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    sql = Path(__file__).resolve().parents[2] / "sql"
    # 뷰에서 칸을 뺄 수 없으므로 v_search_chunks에 기대는 뷰를 지웠다가 다시 만든다
    op.execute("""
    DROP VIEW v_card_unknown_jdc;
    DROP VIEW v_posting_requirements;
    DROP VIEW v_search_chunks;
    CREATE VIEW v_search_chunks AS
    SELECT c.chunk_id, c.doc_id, d.doc_type, d.tier, d.stages, d.disclosure, d.status,
           c.sec, c.heading, c.topic, c.dept, c.level, c.ct_band, c.related, c.forbid,
           c.chunk_text, c.embed_text, c.embedding, c.embed_model,
           needs_onprem(d.tier) AS onprem, d.paired_doc
    FROM doc_chunks c JOIN company_docs d USING (doc_id)
    WHERE d.is_active;
    """)
    op.execute((sql / "0008_req_level.sql").read_text(encoding="utf-8"))
    op.execute("""
    CREATE VIEW v_card_unknown_jdc AS
    SELECT c.chunk_id, r.jdc
    FROM v_search_chunks c, unnest(c.related) AS r(jdc)
    WHERE c.doc_id LIKE 'CRT-CARD%'
      AND r.jdc LIKE 'JDC-%'
      AND NOT EXISTS (SELECT 1 FROM doc_chunks j WHERE j.doc_id LIKE 'CRT-JDC-%' AND j.sec = r.jdc);
    DROP INDEX doc_chunks_algo;
    ALTER TABLE doc_chunks DROP COLUMN algo;
    """)
