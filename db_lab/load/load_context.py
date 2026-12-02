"""[정본은 이력서 세션 (11-07 16:21 계정주 #14). db_lab에는 적재 순서를 맞추려고 둔 사본.]
고정 주입 문맥(prompt_contexts) 적재 — 검색하지 않고 1차 프롬프트에 그대로 넣는 글 (11-07).

사용:
  python -m load.load_context company_overview "corpus_extra\\00_회사서비스개요.md"
첫 줄의 '# 제목'은 빼고 본문만 넣는다. 같은 key의 이전 판은 is_active=false로 남긴다(지우지 않음).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from load.common import connect

KEYS = {"company_overview"}          # 1차 평가 프롬프트가 읽는 key (screening/evaluate.py)


def body_of(path: Path) -> str:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    body = "\n".join(lines).strip()
    if len(body) < 100:
        raise SystemExit(f"{path.name}: 본문이 너무 짧습니다 ({len(body)}자)")
    return body


def load(conn, key: str, body: str) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT body FROM prompt_contexts WHERE key=%s AND is_active", (key,))
        row = cur.fetchone()
        if row and row[0] == body:
            cur.execute("SELECT version FROM prompt_contexts WHERE key=%s AND is_active", (key,))
            return cur.fetchone()[0]                      # 같은 내용이면 새 판을 만들지 않는다
        cur.execute("UPDATE prompt_contexts SET is_active=false, updated_at=now() WHERE key=%s AND is_active", (key,))
        cur.execute("""INSERT INTO prompt_contexts (key, version, body)
                       VALUES (%s, COALESCE((SELECT max(version) FROM prompt_contexts WHERE key=%s), 0) + 1, %s)
                       RETURNING version""", (key, key, body))
        return cur.fetchone()[0]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("key", choices=sorted(KEYS))
    ap.add_argument("file", type=Path)
    ap.add_argument("--db-url")
    a = ap.parse_args(argv)
    body = body_of(a.file)
    with connect(a.db_url) as conn:
        v = load(conn, a.key, body)
    print(f"{a.key} v{v} 적재 ({len(body)}자)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
