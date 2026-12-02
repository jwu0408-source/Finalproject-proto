"""검색 근거 범위 트리거, 공고 구간 이름 ↔ 최소 경력 CHECK

Revision ID: 0004
"""
from pathlib import Path
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0004_guards.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
    ALTER TABLE job_postings DROP CONSTRAINT job_postings_band_matches_min;
    DROP TRIGGER resume_evidence_scope ON resume_evidence;
    DROP FUNCTION guard_evidence_scope();
    """)
