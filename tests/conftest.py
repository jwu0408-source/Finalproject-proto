"""S0 DB 테스트 공통. S0_TEST_URL(postgresql://… 형식)이 있을 때만 돈다 — 그 DB의 public 스키마를 지우고 다시 만든다.
운영 DB를 쓰지 말 것. 마이그레이션은 db_lab(0031)의 alembic을 그대로 쓴다."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]
DB_LAB = ROOT / "db_lab"
os.environ.setdefault("STAFF_DEV_HEADER", "1")      # 시험은 X-Staff 헤더로 담당관을 흉내 낸다(운영은 세션 쿠키). 담당관 로그인 시험은 이 값을 지우고 돌린다.
S0_URL = os.environ.get("S0_TEST_URL")
needs_db = pytest.mark.skipif(not S0_URL, reason="S0_TEST_URL 없음")

if str(DB_LAB) not in sys.path:          # db_lab/load(load_docs: 코퍼스 적재)만 테스트 준비에 쓴다
    sys.path.insert(0, str(DB_LAB))


@pytest.fixture(scope="session")
def s0_db_url():
    if not S0_URL:
        pytest.skip("S0_TEST_URL 없음")
    from alembic import command
    from alembic.config import Config
    plain = S0_URL.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(plain, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    cfg = Config(str(DB_LAB / "alembic.ini"))
    cfg.set_main_option("script_location", str(DB_LAB / "migrations"))
    cfg.cmd_opts = type("o", (), {"x": [f"url=postgresql+psycopg://{plain.split('://', 1)[1]}"]})()
    command.upgrade(cfg, "head")
    with psycopg.connect(plain) as c:
        from load import load_docs
        for f in sorted((DB_LAB / "corpus").glob("*.md")):
            load_docs.load_file(c, f, load_docs.parse_file(f), False, None)
        c.execute("SELECT snapshot_corpus('s0test', 'test')")      # 적재 뒤 판 보관·활성
        c.commit()
    return plain


@pytest.fixture
def conn(s0_db_url):
    # autocommit: 열린 트랜잭션을 남기면 PostgresSaver.setup의 CREATE INDEX CONCURRENTLY가 끝나기를 기다리며 멈춘다
    with psycopg.connect(s0_db_url, autocommit=True) as c:
        yield c


_counter = {"n": 0}


@pytest.fixture
def new_app(conn):
    """fixtures의 이력서 한 명을 새 지원 건으로 적재하고 application_id를 돌려준다(테스트마다 새 후보)."""
    from interview_app.s0.lab.load_resumes import load_one

    def make(base: str = "T01_kim", posting: str | None = None, summarizer=None, embedder=None) -> int:
        _counter["n"] += 1
        d = json.loads((DB_LAB / "fixtures" / f"{base}.json").read_text(encoding="utf-8"))
        d["candidate_code"] = f"{d['candidate_code']}_{_counter['n']}"
        if posting:
            d["posting_code"] = posting
        load_one(conn, d, False, summarizer, embedder)
        conn.commit()
        return conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                               WHERE c.candidate_code=%s""", (d["candidate_code"],)).fetchone()[0]
    return make
