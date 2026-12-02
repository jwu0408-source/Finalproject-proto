"""지원자 계정·세션, 지원서 수정 마감 검사, 문의, 동의 기록 (E-01, PROPOSAL_0034 개정 2판)

Revision ID: 0034
"""
from pathlib import Path
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0034_applicant_accounts.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0034_down.sql").read_text(encoding="utf-8"))
