"""담당관 결정 기록·상태 전이(허용 전이만)·일정과 변경 이력·합격 후 가드 연결·화면용 뷰

Revision ID: 0017
"""
from pathlib import Path
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0017_decision_flow.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0017_down.sql").read_text(encoding="utf-8"))
