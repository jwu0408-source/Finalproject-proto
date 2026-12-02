"""응시 안내(7일)·장치 점검·불참·안내·보관 기한·정책 표 + 평가 순위·예비 합격자·공고 평가 완료

Revision ID: 0026
"""
from pathlib import Path
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0026_invite_ranking.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0026_down.sql").read_text(encoding="utf-8"))
