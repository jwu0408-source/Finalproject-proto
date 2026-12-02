"""11-07 계정주 결정: 라우팅 함수, 장애 회고 공개판↔상세판(paired_doc), JD 요건 뷰, TAL-02, 짝 분리, 공고 5개

Revision ID: 0007
"""
from pathlib import Path
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0007_1107.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0007_down.sql").read_text(encoding="utf-8"))
