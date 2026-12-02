"""종합(S3) 보고서: final_report·ref·llm_call, 감정 참고(interview_affect_run·affect·value·note, affect_axis), report_ready, 화면 뷰

Revision ID: 0025
"""
from pathlib import Path
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0025_final_report.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0025_down.sql").read_text(encoding="utf-8"))
