"""화상 면접 저장: interview_session·turn·evidence·eval·result·final_decisions·llm_call·context_eval + 화상 짝 5개 + 검사 트리거

Revision ID: 0024
"""
from pathlib import Path
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0024_interview.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0024_down.sql").read_text(encoding="utf-8"))
