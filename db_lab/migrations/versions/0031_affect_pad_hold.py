"""감정 얼굴만·PAD 5지표(pad_map·trait 판·문항별 PAD·지표·z 뷰), 보류 3일 자동 불합격(시스템 결정), 재발송 없음, 장치 점검 화상만, JP-BE-02 2명

Revision ID: 0031
"""
from pathlib import Path
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0031_affect_pad_hold.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0031_down.sql").read_text(encoding="utf-8"))
