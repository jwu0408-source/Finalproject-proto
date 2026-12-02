"""담당관 로그인(E-02)·메일 발송 기록(E-12): staff_accounts · staff_sessions · mail_log (PROPOSAL_0038, 계정주 11-14)

Revision ID: 0038
"""
from pathlib import Path
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0038_staff_mail.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0038_down.sql").read_text(encoding="utf-8"))
