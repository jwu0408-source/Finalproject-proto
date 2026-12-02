"""해결된 장애 회고 = tier 3 허용(전환기 tier 2·3), 1차 기술수행 짝에 incident 포함

Revision ID: 0005
"""
from pathlib import Path
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0005_incident_tier3.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("""
    UPDATE retrieval_pairs SET target_doc_types = '{project}' WHERE query_kind = 'tech_vs_project';
    ALTER TABLE company_docs DROP CONSTRAINT company_docs_incident_tier;
    ALTER TABLE company_docs DROP CONSTRAINT company_docs_open_issue_confidential;
    ALTER TABLE company_docs ADD CONSTRAINT company_docs_check6
        CHECK (doc_type NOT IN ('incident','open_issue') OR tier IN (1,2));
    ALTER TABLE company_docs DROP CONSTRAINT company_docs_tier3_types;
    ALTER TABLE company_docs ADD CONSTRAINT company_docs_check2 CHECK (tier <> 3 OR doc_type = 'project');
    """)
