"""옛 HRQ s2([대체됨])를 resume_vs_hrq·tech_vs_hrq_req 대상에서 뺌: retrieval_pairs.exclude_secs

Revision ID: 0015
"""
from pathlib import Path
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0015_exclude_old_s2.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0015_down.sql").read_text(encoding="utf-8"))
