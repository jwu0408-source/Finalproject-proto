"""코딩 추천 기준 등급별: gate_coding_by_grade, v_final_ranking.gate_pass를 3번 문제 등급 기준으로

Revision ID: 0028
"""
from pathlib import Path
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0028_gate_by_grade.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0028_down.sql").read_text(encoding="utf-8"))
