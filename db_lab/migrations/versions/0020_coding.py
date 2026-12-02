"""코딩 테스트 저장: coding_session(지원 건 연결)·problem(판본)·wrong_code·case·attempt·submission·review·result + 검사 트리거

Revision ID: 0020
"""
from pathlib import Path
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0020_coding.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0020_down.sql").read_text(encoding="utf-8"))
