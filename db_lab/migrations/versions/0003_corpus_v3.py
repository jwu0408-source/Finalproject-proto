"""corpus_v3(진짜 셋) 맞춤: 회사 문서·청크 META v0.3, 검색 짝, 언어 ⊇, 경력 구간, 1차 점수 제거

Revision ID: 0003
"""
from pathlib import Path
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0003_corpus_v3.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0003_down.sql").read_text(encoding="utf-8"))
