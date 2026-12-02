"""화상 보충 질문(kind supp, supp_of)과 interview_result.provisional(확정 아님) (OPEN-C2)

Revision ID: 0033
"""
from pathlib import Path
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0033_supp_provisional.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0033_down.sql").read_text(encoding="utf-8"))
