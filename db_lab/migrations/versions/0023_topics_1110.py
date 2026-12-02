"""1110a 새 topic PAY·FAC·CSB: company_docs·doc_chunks·job_postings topic CHECK 넓힘

Revision ID: 0023
"""
from pathlib import Path
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0023_topics_1110.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0023_down.sql").read_text(encoding="utf-8"))
