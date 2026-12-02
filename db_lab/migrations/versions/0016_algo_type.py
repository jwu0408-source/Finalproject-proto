"""알고리즘 유형표 algo_type·등급별 허용표 grade_allowed_type·algo_key_of()·v_jdc_algo, doc_chunks.algo = 키(FK)

Revision ID: 0016
"""
from pathlib import Path
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0016_algo_type.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0016_down.sql").read_text(encoding="utf-8"))
