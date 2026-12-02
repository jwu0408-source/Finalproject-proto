"""1차 평가: 보유기술 단위, HRQ s2 지정 검색, 부서 탐색, 요건 라벨, 항목별 유사도·LLM 의견

Revision ID: 0006
이력서 세션 초안을 DB 세션이 합침 (11-06 18시 30분, 계정주: README_0006 5절 a~e 모두 ①).
"""
from pathlib import Path
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0006_screening_eval.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0006_down.sql").read_text(encoding="utf-8"))
