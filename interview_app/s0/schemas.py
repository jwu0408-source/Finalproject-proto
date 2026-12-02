"""S0 재개 값 스키마. 재개 값은 pydantic으로 검증하고 phase를 검사한다 (CLAUDE.md §1 LangGraph 규칙)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, field_validator

PHASE_HR1 = "HR1"          # 10_architecture §2 MainState.phase


class HrDecision(BaseModel):
    """⏸ hr_screen 재개 값. 판단은 사람(담당관)이다 — 'system:' 결정자는 사람이 낼 수 없다."""
    phase: Literal["HR1"]
    decision: Literal["pass", "reject", "hold"]
    decided_by: str
    reason: str                       # 20절 8.4: 담당관은 결정과 사유를 반드시 입력
    evaluation_id: int | None = None  # 참고한 AI 평가

    @field_validator("decided_by", "reason")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("비어 있을 수 없습니다")
        return v

    @field_validator("decided_by")
    @classmethod
    def _human_only(cls, v: str) -> str:
        if v.lower().startswith("system:"):
            raise ValueError("system: 결정자는 시스템 노드만 쓴다 (DB 0031 guard_system_decision)")
        return v


class HoldExpired(BaseModel):
    """⏸ hr_screen 재개 값 (스케줄러). 보류 기간이 지났을 때만 쓰며, 판정은 DB 트리거(HOLD_NOT_EXPIRED)가 한다."""
    phase: Literal["HR1"]
    hold_expired: Literal[True]


class SaveResult(BaseModel):
    decision_id: int | None
    status: str | None
    flag: str | None = None           # DB 트리거 오류 코드를 그대로 (예: STATUS_TRANSITION)
