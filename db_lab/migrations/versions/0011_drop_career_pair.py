"""career_vs_project 짝 미채택 (행 삭제)

Revision ID: 0011
"""
from pathlib import Path
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parents[2] / "sql" / "0011_drop_career_pair.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
    INSERT INTO retrieval_pairs (query_kind, source_fields, target_doc_types, target_tiers, target_stage,
                                 filter_by, method, top_k, phase, status)
    VALUES ('career_vs_project', '{career_duty,skills}', '{project}', '{3}', '1차',
            '{dept,level}', 'hybrid', 3, 'screening', 'proposed');
    """)
