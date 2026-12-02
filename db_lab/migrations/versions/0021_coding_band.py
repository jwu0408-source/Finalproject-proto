"""coding_result: 면접 난이도 밴드 산출 기록(band_*·rule_band)·3번 NLI 검사(nli_check) — 코딩 TRD CT-37

Revision ID: 0021
"""
from pathlib import Path
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0021_coding_band.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0021_down.sql").read_text(encoding="utf-8"))
