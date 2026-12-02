"""예비 합격자 충원 미달(fill_score_min·preliminary_reason) + 3번 등급 검사 트리거

Revision ID: 0029
"""
from pathlib import Path
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0029_preliminary_fill.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0029_down.sql").read_text(encoding="utf-8"))
