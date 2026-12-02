"""screening_labels.kind = required | preferred 만 (옛 core·experience 정리)

Revision ID: 0012
"""
from pathlib import Path
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parents[2] / "sql" / "0012_label_kind.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
    ALTER TABLE screening_labels DROP CONSTRAINT screening_labels_kind_check;
    ALTER TABLE screening_labels ADD CONSTRAINT screening_labels_kind_check
        CHECK (kind IN ('required','preferred','core','experience'));
    """)
