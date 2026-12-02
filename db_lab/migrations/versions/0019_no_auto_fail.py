"""자동 탈락 없앰: screening_filters.note(필수 요건 없음·경력 범위 비고), submitted→screen_failed 전이 삭제, 기존 탈락 건 submitted로

Revision ID: 0019
"""
from pathlib import Path
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0019_no_auto_fail.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0019_down.sql").read_text(encoding="utf-8"))
