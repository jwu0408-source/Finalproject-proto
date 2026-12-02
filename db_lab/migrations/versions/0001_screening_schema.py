"""1차 서류 범위 스키마 (DB TRD 11-06 v0.1)

Revision ID: 0001
"""
from pathlib import Path
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0001_schema.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    # 체크포인터 테이블(PostgresSaver)과 vector 확장은 지우지 않는다
    op.execute("""
    DROP VIEW IF EXISTS v_hard_filter, v_relevant_months, v_applicant_coding_langs;
    DROP TABLE IF EXISTS resume_text_units CASCADE;
    DROP FUNCTION IF EXISTS guard_post_pass_unit();
    DROP TABLE IF EXISTS screening_evaluations, rubrics, resume_evidence, screening_filters,
      retrieval_pairs, doc_chunks, company_docs, resume_text_units, resume_essays, resume_projects,
      resume_skill_items, resume_skills, resume_trainings, resume_certs, resume_careers, resume_awards,
      resume_educations, resumes, applications, candidate_pii, candidates, job_descriptions,
      posting_skills, job_postings, prompt_contexts, skill_field_map, skill_aliases, skills, job_families;
    """)
