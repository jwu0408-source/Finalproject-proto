"""구글 가입·로그인: 연결 표, 비밀번호·휴대폰 NULL 허용 (계정주 11-15)

Revision ID: 0040
"""
from pathlib import Path
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[2] / "sql"


def upgrade() -> None:
    op.execute((SQL / "0040_google_signup.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute((SQL / "0040_down.sql").read_text(encoding="utf-8"))
