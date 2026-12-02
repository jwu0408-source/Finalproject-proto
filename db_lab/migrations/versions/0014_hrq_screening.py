"""1차 서류 평가 재설계: 결론 칸, 요건 뷰 → HRQ 요건 항목, 짝 변경, <hrq> 트리거, resume_similarity.rrf_score

Revision ID: 0014
"""
from pathlib import Path
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0014_hrq_screening.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0014_down.sql").read_text(encoding="utf-8"))
