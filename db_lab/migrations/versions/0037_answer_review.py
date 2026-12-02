"""인식 글 확인·수정(E-07)·글로 답하기(E-06): interview_turn 칸 4개 + v_interview_answer_review (PROPOSAL_0037, 계정주 11-13)

Revision ID: 0037
"""
from pathlib import Path
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0037_answer_review.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0037_down.sql").read_text(encoding="utf-8"))
