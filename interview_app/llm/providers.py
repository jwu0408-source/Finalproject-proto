"""LLM 제공자. 라우팅 판단은 router.py가 하고, 여기는 호출만 한다.

- AnthropicProvider = 외부 API (tier 0·3 내용만 받음), OllamaProvider = 온프레미스, FakeProvider = 테스트·가짜 LLM 흐름용.
- 401·403은 AuthError (재시도 없이 멈춤, 10 §11). 그 밖의 실패는 LLMError.
- 키는 환경 변수에서만 읽고 예외 메시지에 싣지 않는다.
"""
from __future__ import annotations

import os
from typing import Callable

import httpx


class LLMError(RuntimeError):
    """호출 실패·시간 초과. 라우터가 재시도한다."""


class AuthError(LLMError):
    """키가 틀렸거나 무효(401·403). 같은 요청을 다시 보내도 소용없으므로 재시도 없이 멈춘다."""


class Provider:
    name: str = ""
    model: str = ""
    is_onprem: bool = False

    def chat(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
             profile: str | None = None) -> str:  # pragma: no cover - 인터페이스
        raise NotImplementedError


class AnthropicProvider(Provider):
    name = "anthropic"
    is_onprem = False

    def __init__(self, model: str | None = None, *, client: httpx.Client | None = None, timeout: float = 120.0,
                 version: str = "2023-06-01", profiles: dict | None = None):
        self.version, self.profiles = version, profiles or {}      # profile = 노드별 생각 단계·노력 설정 (settings llm.anthropic_profiles)
        self.model = model or os.environ.get("ANTHROPIC_MODEL", "")
        self._key = os.environ.get("ANTHROPIC_API_KEY", "")
        self._client = client or httpx.Client(timeout=timeout)
        self.max_tokens = 4000

    def chat(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
             profile: str | None = None) -> str:
        if not self._key or not self.model:
            raise AuthError("ANTHROPIC_API_KEY 또는 ANTHROPIC_MODEL이 .env에 없습니다")
        try:
            r = self._client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self._key, "anthropic-version": self.version},
                json={"model": self.model, "max_tokens": max_tokens or self.max_tokens,
                      "messages": [{"role": "user", "content": prompt}], **({"system": system} if system else {}),
                      **self._profile_fields(profile)},
            )
        except httpx.HTTPError as e:
            raise LLMError(f"Anthropic 연결 실패: {type(e).__name__}") from None
        if r.status_code in (401, 403):
            raise AuthError(f"Anthropic 인증 오류 {r.status_code}")
        if r.status_code != 200:
            raise LLMError(f"Anthropic 오류 {r.status_code}")
        body = r.json()
        if body.get("stop_reason") in ("max_tokens", "refusal"):      # 잘림·거절은 쓸 수 없는 응답 → 재시도/대체 경로
            raise LLMError(f"Anthropic 응답 사용 불가 (stop_reason={body.get('stop_reason')})")
        blocks = body.get("content") or []
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


    def _profile_fields(self, profile: str | None) -> dict:
        p = self.profiles.get(profile) if profile else None
        if not p:
            return {}
        out = {"output_config": {"effort": p["effort"]}}
        if p.get("thinking"):                                       # haiku는 thinking 종류를 받지 않는다(effort만) — 프로필에서 thinking을 빼면 안 보낸다
            out["thinking"] = {"type": p["thinking"]}
        return out


class OllamaProvider(Provider):
    name = "ollama"
    is_onprem = True

    def __init__(self, model: str, *, host: str | None = None, client: httpx.Client | None = None, timeout: float = 300.0):
        self.model = model
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        self._client = client or httpx.Client(timeout=timeout)

    def chat(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
             profile: str | None = None) -> str:
        body = {"model": self.model, "stream": False, "format": "json",
                "options": {"temperature": 0, "num_ctx": 8192, "num_predict": max_tokens or 1024},
                "messages": ([{"role": "system", "content": system}] if system else [])
                            + [{"role": "user", "content": prompt}]}
        if "qwen3" in self.model:
            body["think"] = False
        try:
            r = self._client.post(f"{self.host}/api/chat", json=body)
        except httpx.HTTPError as e:
            raise LLMError(f"Ollama 연결 실패({self.host}): {type(e).__name__}") from None
        if r.status_code != 200:
            raise LLMError(f"Ollama 오류 {r.status_code} (모델 '{self.model}'이 ollama list에 있는지 확인)")
        return r.json()["message"]["content"]


class FakeProvider(Provider):
    """가짜 LLM. replies 순서대로 돌려주고, 항목이 예외면 던진다. 호출 기록은 calls에 쌓인다."""

    def __init__(self, replies: list | Callable[[str], str] | None = None, *, name: str = "fake",
                 model: str = "fake-1", is_onprem: bool = False):
        self.name, self.model, self.is_onprem = name, model, is_onprem
        self._replies = replies if replies is not None else (lambda p: "{}")
        self._i = 0
        self.calls: list[str] = []
        self.systems: list[str | None] = []

    def chat(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
             profile: str | None = None) -> str:
        self.calls.append(prompt)
        self.systems.append(system)
        if callable(self._replies):
            return self._replies(prompt)
        item = self._replies[min(self._i, len(self._replies) - 1)]
        self._i += 1
        if isinstance(item, Exception):
            raise item
        return item
