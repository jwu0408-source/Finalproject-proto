"""공고 마감 날짜(apply_until·close_at)·재량 마감, 응시 기한 = min(발송 + 7일, 마감), 마감 뒤 멈춘 건 no_show, 평가 완료에 마감 조건, device_check.phase

Revision ID: 0030
"""
from pathlib import Path
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0030_posting_close.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0030_down.sql").read_text(encoding="utf-8"))
