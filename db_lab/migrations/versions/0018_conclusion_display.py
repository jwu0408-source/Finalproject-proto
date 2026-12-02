"""화면용 결론 칸 conclusion_display(보류·실패 = 빈칸), 원값은 detail_* (상세 전용)

Revision ID: 0018
"""
from pathlib import Path
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0018_conclusion_display.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0018_down.sql").read_text(encoding="utf-8"))
