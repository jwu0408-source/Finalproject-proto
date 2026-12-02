"""공고 발표일·코딩 언어·시간, 문제 내리기 사유 (PROPOSAL_0039, 계정주 11-14)

Revision ID: 0039
"""
from pathlib import Path
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0039_posting_coding_retire.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0039_down.sql").read_text(encoding="utf-8"))
