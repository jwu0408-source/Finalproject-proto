"""응시 기간(exam_from, close_at=끝)·마지막 시작 시각·공고 출처·코딩 오류 기록 (계정주 결정 11-13, α안)

Revision ID: 0035
"""
from pathlib import Path
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0035_exam_window.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0035_down.sql").read_text(encoding="utf-8"))
