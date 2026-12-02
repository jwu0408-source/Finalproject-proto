"""DB 연결·오류 코드 한 곳. 상태 변경은 호출하는 쪽이 `with conn.transaction()`으로 묶는다."""
from __future__ import annotations

import os
import re

import psycopg

_CODE = re.compile(r"^([A-Z][A-Z0-9_]+):")


def plain_url(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


def connect(url: str | None = None) -> psycopg.Connection:
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL이 없습니다 (.env).")
    return psycopg.connect(plain_url(url))


def error_code(exc: BaseException) -> str:
    """DB 트리거가 낸 오류 문장 앞의 코드(STATUS_TRANSITION 등). 없으면 SQLSTATE."""
    diag = getattr(exc, "diag", None)
    msg = (diag.message_primary if diag else None) or str(exc)
    m = _CODE.match(msg)
    return m.group(1) if m else (getattr(diag, "sqlstate", None) or type(exc).__name__)
