"""기술 카드 조회: JD 역량 ID → 카드 (cards_for_jdc), 카드 related 검사 뷰

Revision ID: 0009
"""
from pathlib import Path
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parents[2] / "sql" / "0009_tech_cards.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("DROP VIEW v_card_unknown_jdc; DROP FUNCTION cards_for_jdc(text);")
