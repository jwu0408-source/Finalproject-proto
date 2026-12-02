"""handoff 표: 1차 합격 뒤 화상 1·2번 입력(면접 확인 필요 목록·결핍 가치·HyDE 가상 문서) (OPEN-E2 (가))

Revision ID: 0032
"""
from pathlib import Path
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0032_handoff.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0032_down.sql").read_text(encoding="utf-8"))
