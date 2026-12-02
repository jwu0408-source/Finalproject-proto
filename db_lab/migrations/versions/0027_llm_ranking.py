"""LLM 순위 에이전트: rank_comparison·llm_ranking(_run)·v_llm_ranking_latest·posting_rank_final, v_final_ranking 바꿈, 이력서 근거 행 맞춤

Revision ID: 0027
"""
from pathlib import Path
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0027_llm_ranking.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0027_down.sql").read_text(encoding="utf-8"))
