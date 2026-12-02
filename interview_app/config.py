"""설정 로더. 숫자는 config/settings.yaml 한 곳에서만 읽는다 (CLAUDE.md §2 '숫자는 한 곳').

- DB 정책 값(hiring_policy, gate_coding_by_grade)은 DB에서 읽고 여기에 다시 적지 않는다.
- 없는 키는 기본값으로 채우지 않고 KeyError로 멈춘다 (코드에 숫자를 숨기지 않기 위해).
- .env 값은 로그·예외 메시지에 싣지 않는다.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = ROOT / "config" / "settings.yaml"
ENV_PATH = ROOT / ".env"


def load_env(path: Path = ENV_PATH) -> list[str]:
    """.env를 읽어 os.environ에 넣는다. 이미 있는 환경 변수가 우선. 읽은 키 이름만 돌려준다(값은 안 돌려줌)."""
    if not path.exists():
        return []
    keys = []
    # utf-8-sig: Windows 메모장이 붙이는 BOM 때문에 첫 줄 변수 이름이 깨지는 것을 막는다
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))
        keys.append(k)
    return keys


class Settings:
    """점(.)으로 이어 쓰는 키 조회. 예: settings.get('interview.branch.deep')"""

    def __init__(self, data: dict[str, Any]):
        self._data = data

    def get(self, path: str) -> Any:
        node: Any = self._data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(f"settings.yaml에 '{path}' 가 없습니다 (코드에 기본값을 두지 않음)")
            node = node[part]
        return node

    def section(self, path: str) -> dict[str, Any]:
        node = self.get(path)
        if not isinstance(node, dict):
            raise KeyError(f"'{path}' 는 묶음이 아닙니다")
        return node


def load_settings(path: Path = SETTINGS_PATH) -> Settings:
    with open(path, encoding="utf-8") as f:
        return Settings(yaml.safe_load(f))
