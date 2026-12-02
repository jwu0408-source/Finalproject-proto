"""응시 접속 신호 exam_heartbeat + v_posting_close_due.last_seen_at (PROPOSAL_0036, 계정주 11-13)

Revision ID: 0036
"""
from pathlib import Path
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0036_exam_heartbeat.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0036_down.sql").read_text(encoding="utf-8"))
