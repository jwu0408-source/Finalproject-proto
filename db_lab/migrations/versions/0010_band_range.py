"""공고 경력 범위 = 구간 범위 (신입 0~23, 주니어 24~59, 시니어 60~), JP-BE-02 상한 23

Revision ID: 0010
"""
from pathlib import Path
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).resolve().parents[2] / "sql" / "0010_band_range.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
    ALTER TABLE job_postings DROP CONSTRAINT job_postings_band_range;
    ALTER TABLE job_postings ADD CONSTRAINT job_postings_band_matches_min CHECK (
      career_level = CASE WHEN min_relevant_months < 24 THEN '신입'
                          WHEN min_relevant_months < 60 THEN '주니어'
                          ELSE '시니어' END);
    UPDATE job_postings SET max_relevant_months = NULL WHERE posting_code = 'JP-BE-02';
    """)
