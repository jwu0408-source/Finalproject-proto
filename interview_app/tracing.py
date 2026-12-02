"""LangSmith 추적 규칙 (OPEN-C5 제안 채택, 10 §12, NFR-08).

- 노드마다 application_id · phase · q_index 태그.
- tier 1·2 내용이 든 호출은 입력·출력을 남기지 않는다. 링크 토큰은 어떤 경우에도 남기지 않는다.
- 이 파일은 '무엇을 남겨도 되는가'만 판단한다. 실제 LangSmith 전송 설정은 환경 변수(LANGSMITH_*)로 한다.
"""
from __future__ import annotations

from typing import Any, Iterable

from .config import Settings


def tags(settings: Settings, **values: Any) -> list[str]:
    """settings.tracing.tags에 적힌 이름만, 'key:value' 꼴로. 값이 None이면 뺀다."""
    names = settings.get("tracing.tags")
    return [f"{k}:{values[k]}" for k in names if values.get(k) is not None]


def allow_io(settings: Settings, tiers: Iterable[int]) -> bool:
    """입력·출력을 추적에 남겨도 되는가. settings.tracing.trace_tiers 밖 tier가 하나라도 있으면 안 된다."""
    allowed = set(settings.get("tracing.trace_tiers"))
    return all(t in allowed for t in tiers)


def scrub(settings: Settings, payload: dict[str, Any], tiers: Iterable[int]) -> dict[str, Any]:
    """추적에 보낼 입력·출력 묶음을 정리한다. tier 1·2가 있으면 통째로 숨기고, 토큰 이름의 칸은 항상 지운다."""
    if not allow_io(settings, tiers):
        return {"hidden": "tier 1·2 내용 포함"}
    never = set(settings.get("tracing.never_log"))
    return {k: ("[hidden]" if k in never else v) for k, v in payload.items()}
