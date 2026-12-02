"""기준 데이터: 직군, 기술 사전, 별칭, 분야 매핑, 검색 짝, 공고 2개

Revision ID: 0002
"""
from pathlib import Path
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0002_seed.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
    DELETE FROM job_postings WHERE posting_code IN ('JP-BE-01','JP-BE-02');
    DELETE FROM retrieval_pairs; DELETE FROM skill_field_map; DELETE FROM skill_aliases;
    DELETE FROM skills; DELETE FROM job_families;
    """)
