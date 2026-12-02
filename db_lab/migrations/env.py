"""Alembic 환경. DATABASE_URL(.env)을 읽고, 마이그레이션은 sql/ 파일을 그대로 실행한다."""
import os
from alembic import context
from sqlalchemy import create_engine, pool

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

url = context.get_x_argument(as_dictionary=True).get("url") or os.environ.get("DATABASE_URL")
if not url:
    raise SystemExit("DATABASE_URL이 없습니다. .env.example을 .env로 복사하세요.")


def run_migrations_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        context.configure(connection=conn, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    run_migrations_online()
