"""LLM 라우터 (RAG-17, 10 §11, CLAUDE.md §2·§3).

- 프롬프트에 tier 1·2 내용이 하나라도 있으면 온프레미스. needs_onprem = tier IN (1,2). '≤2' 같은 비교는 쓰지 않는다.
- tier 0은 외부 가능이지만 본·꼬리 질문 검색에서는 제외(키 조회·지정 검색만) — 그건 검색 쪽 규칙이라 여기서 다루지 않는다.
- 국외 전송 동의가 없으면 외부로 보내지 않는다(전부 온프레미스).
- 외부로 나가는 글은 보내기 직전 banned 낱말을 다시 검사한다. 걸리면 assert.
- 실패 처리: 재시도 retry_on_fail회(settings), 401·403은 재시도 없이 AuthError, 형식 오류는 1회 재요청 뒤 fallback + flags.
- 호출마다 audit에 (provider, model, min_tier, node, route)를 남긴다 — DB interview_llm_call 행의 원천.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Iterable, TypeVar

from pydantic import BaseModel, ValidationError

from ..config import Settings
from .providers import AuthError, LLMError, Provider

T = TypeVar("T", bound=BaseModel)

VALID_TIERS = frozenset({0, 1, 2, 3})
ONPREM_TIERS = frozenset({1, 2})


class RoutingViolation(AssertionError):
    """tier 1·2 내용을 외부로 보내려 했거나, 금지 낱말이 든 글을 외부로 보내려 했다 (T-100)."""


@dataclass
class LLMCall:
    node: str
    route: str            # 'onprem' | 'external'
    provider: str
    model: str
    min_tier: int | None
    attempts: int = 1
    ok: bool = True


@dataclass
class Structured:
    value: object
    used_fallback: bool
    flags: list[str] = field(default_factory=list)


def needs_onprem(tiers: Iterable[int]) -> bool:
    ts = set(tiers)
    bad = ts - VALID_TIERS
    if bad:
        raise RoutingViolation(f"허용되지 않는 tier: {sorted(bad)} (tier 4는 적재도 거부)")
    return bool(ts & ONPREM_TIERS)


def parse_json(text: str) -> dict | None:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        out = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return out if isinstance(out, dict) else None


class LLMRouter:
    def __init__(self, settings: Settings, *, external: Provider, onprem: Provider):
        assert onprem.is_onprem, "onprem 자리에 온프레미스가 아닌 제공자를 넣을 수 없다"
        assert not external.is_onprem, "external 자리에 온프레미스 제공자를 넣을 수 없다"
        self.external, self.onprem = external, onprem
        self.retries = int(settings.get("llm.retry_on_fail"))
        self.audit: list[LLMCall] = []

    def route_for(self, tiers: Iterable[int], *, consent_overseas: bool = True) -> str:
        if needs_onprem(tiers) or not consent_overseas:
            return "onprem"
        return "external"

    def call(self, prompt: str, tiers: Iterable[int] = (), *, node: str, consent_overseas: bool = True,
             banned_words: Iterable[str] = (), system: str | None = None, max_tokens: int | None = None,
             profile: str | None = None) -> str:
        tiers = tuple(tiers)
        route = self.route_for(tiers, consent_overseas=consent_overseas)
        provider = self.onprem if route == "onprem" else self.external

        # 마지막 방어선: 위 판단이 어디선가 깨져도 여기서 멈춘다 (T-100)
        if provider is self.external:
            assert not needs_onprem(tiers), "tier 1·2 내용을 외부 API로 보내려 했다"
            assert consent_overseas, "국외 전송 동의 없이 외부 API로 보내려 했다"
            hit = [w for w in banned_words if w and (w in prompt or w in (system or ""))]
            if hit:
                raise RoutingViolation(f"외부로 보내는 글에 금지 낱말이 남아 있다: {len(hit)}개")

        rec = LLMCall(node=node, route=route, provider=provider.name, model=provider.model,
                      min_tier=min(tiers) if tiers else None, attempts=0)
        self.audit.append(rec)
        last: Exception | None = None
        for _ in range(1 + self.retries):
            rec.attempts += 1
            try:
                return provider.chat(prompt, system=system, max_tokens=max_tokens, profile=profile)
            except AuthError:
                rec.ok = False
                raise                          # 401·403: 재시도 없이 멈춤, 운영자 알림은 호출한 쪽이
            except LLMError as e:
                last = e
        rec.ok = False
        raise LLMError(f"{provider.name} 호출 실패 ({rec.attempts}회 시도): {last}")

    def call_structured(self, prompt: str, schema: type[T], tiers: Iterable[int] = (), *, node: str,
                        fallback: object, consent_overseas: bool = True,
                        banned_words: Iterable[str] = ()) -> Structured:
        """pydantic 검증 실패 → 1회 재요청 → 대체 경로(fallback) + flags. LLM 호출 자체가 끝내 실패해도 대체 경로."""
        flags: list[str] = []
        for attempt in (1, 2):
            try:
                text = self.call(prompt, tiers, node=node, consent_overseas=consent_overseas, banned_words=banned_words)
            except AuthError:
                raise
            except LLMError:
                flags.append(f"{node}:llm_failed")
                return Structured(fallback, True, flags)
            data = parse_json(text)
            if data is not None:
                try:
                    return Structured(schema.model_validate(data), False, flags)
                except ValidationError:
                    pass
            flags.append(f"{node}:bad_format_{attempt}")
        flags.append(f"{node}:fallback")
        return Structured(fallback, True, flags)
