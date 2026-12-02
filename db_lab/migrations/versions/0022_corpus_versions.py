"""코퍼스 판 관리: corpus_versions·chunk_versions(쌓기만), 1차 기록 4개의 근거 FK → (판, 청크), snapshot_corpus()

Revision ID: 0022
"""
from pathlib import Path
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0022_corpus_versions.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0022_down.sql").read_text(encoding="utf-8"))
