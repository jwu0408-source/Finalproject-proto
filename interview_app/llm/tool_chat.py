"""도구 호출(tool use)이 되는 채팅 모델 (LangChain BaseChatModel) — S2 면접관 에이전트용 (AGENT_LEAD_S2, CLAUDE.md §1-1).

- ToolNode + tools_condition 루프가 이 모델을 부른다. Anthropic Messages API를 직접 부른다(이 프로젝트의 anthropic-version·output_config 규칙을 그대로 쓰려고
  langchain-anthropic을 쓰지 않는다). thinking은 쓰지 않는다(도구 루프에서 thinking 블록을 되돌려 보내야 하는 복잡도를 피함, effort만).
- 보내기 직전 `guard(text)`를 부른다: 금지 낱말(이름·학교·tier 1·2 forbid 낱말)이 남아 있으면 예외 → 보내지 않는다. 에이전트 맥락에는 tier 1·2 원문이 들어가지 않는다.
- 도구는 한 번에 하나만(`disable_parallel_tool_use`): 상태를 바꾸는 도구가 병렬로 돌면 안 된다.
- 401·403은 AuthError(재시도 없이 멈춤), 그 밖의 실패·시간 초과는 LLMError(호출한 쪽이 규칙판 방식으로 대신 처리).
- FakeToolChat: 테스트용(스크립트가 메시지를 보고 다음 AIMessage를 돌려줌).
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Callable

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ConfigDict, Field

from interview_app.llm.providers import AuthError, LLMError


class GuardViolation(AssertionError):
    """외부로 보낼 글에 금지 낱말이 남았다(보내지 않음)."""


def _anthropic_tool(openai_tool: dict) -> dict:
    f = openai_tool["function"]
    return {"name": f["name"], "description": f.get("description", ""), "input_schema": f.get("parameters") or {"type": "object", "properties": {}}}


def to_anthropic(messages: list[BaseMessage]) -> tuple[str, list[dict]]:
    """LangChain 메시지 → (system 글, Anthropic messages). 같은 역할이 이어지면 한 메시지로 합친다."""
    system_parts: list[str] = []
    out: list[dict] = []

    def push(role: str, blocks: list[dict]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in messages:
        if isinstance(m, SystemMessage):
            system_parts.append(str(m.content))
        elif isinstance(m, ToolMessage):
            push("user", [{"type": "tool_result", "tool_use_id": m.tool_call_id, "content": str(m.content)}])
        elif isinstance(m, AIMessage):
            blocks: list[dict] = []
            if str(m.content or "").strip():
                blocks.append({"type": "text", "text": str(m.content)})
            for tc in m.tool_calls or []:
                blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc.get("args") or {}})
            push("assistant", blocks or [{"type": "text", "text": "(없음)"}])
        else:                                                    # HumanMessage 등
            push("user", [{"type": "text", "text": str(m.content)}])
    return "\n\n".join(system_parts), out


class AnthropicToolChat(BaseChatModel):
    model: str
    api_version: str
    max_tokens: int = 1500
    effort: str | None = "medium"
    timeout: float = 120.0
    tool_specs: list[dict] = Field(default_factory=list)
    guard: Callable[[str], None] | None = None
    trace: list = Field(default_factory=list)                    # 호출 기록 (provider·model·min_tier·seconds·tokens) — 감사 표의 원천
    model_config = ConfigDict(arbitrary_types_allowed=True)

    @property
    def _llm_type(self) -> str:
        return "anthropic-tool-chat"

    def bind_tools(self, tools, **kwargs):                       # noqa: ANN001
        return self.model_copy(update={"tool_specs": [_anthropic_tool(convert_to_openai_tool(t)) for t in tools]})

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            raise AuthError("ANTHROPIC_API_KEY가 .env에 없습니다")
        system, msgs = to_anthropic(messages)
        if self.guard:
            self.guard(json.dumps(msgs, ensure_ascii=False))          # 우리가 쓴 고정 시스템 글은 제외(지원자·문서에서 온 글만 검사)
        body: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens, "messages": msgs}
        if system:
            body["system"] = system
        if self.effort:
            body["output_config"] = {"effort": self.effort}
        if self.tool_specs:
            body["tools"] = self.tool_specs
            body["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        t0 = time.time()
        try:
            r = httpx.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": key, "anthropic-version": self.api_version}, json=body,
                           timeout=self.timeout)
        except httpx.HTTPError as e:
            raise LLMError(f"Anthropic 연결 실패: {type(e).__name__}") from None
        if r.status_code in (401, 403):
            raise AuthError(f"Anthropic 인증 오류 {r.status_code}")
        if r.status_code != 200:
            raise LLMError(f"Anthropic 오류 {r.status_code}")
        data = r.json()
        if data.get("stop_reason") in ("max_tokens", "refusal"):
            raise LLMError(f"Anthropic 응답 사용 불가 (stop_reason={data.get('stop_reason')})")
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        calls = [{"name": b["name"], "args": b.get("input") or {}, "id": b["id"], "type": "tool_call"}
                 for b in data.get("content", []) if b.get("type") == "tool_use"][:1]          # 한 번에 하나(병렬 금지가 안 지켜져도 첫 번째만)
        use = data.get("usage") or {}
        self.trace.append({"provider": "anthropic", "model": self.model, "min_tier": 3, "seconds": round(time.time() - t0, 2),
                           "tokens_in": use.get("input_tokens"), "tokens_out": use.get("output_tokens")})
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text, tool_calls=calls))])


class FakeToolChat(BaseChatModel):
    """테스트용: script(messages) → AIMessage. guard·trace는 실제 모델과 같은 모양."""
    script: Callable[[list[BaseMessage]], AIMessage]
    guard: Callable[[str], None] | None = None
    tool_specs: list[dict] = Field(default_factory=list)
    seen: list = Field(default_factory=list)                      # 모델이 받은 메시지 전체(누출 시험용)
    trace: list = Field(default_factory=list)
    model: str = "fake-agent"
    model_config = ConfigDict(arbitrary_types_allowed=True)

    @property
    def _llm_type(self) -> str:
        return "fake-tool-chat"

    def bind_tools(self, tools, **kwargs):                       # noqa: ANN001
        return self.model_copy(update={"tool_specs": [_anthropic_tool(convert_to_openai_tool(t)) for t in tools]})

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        system, msgs = to_anthropic(messages)
        text = system + "\n" + json.dumps(msgs, ensure_ascii=False)
        if self.guard:
            self.guard(json.dumps(msgs, ensure_ascii=False))
        self.seen.append(text)
        ai = self.script(messages)
        self.trace.append({"provider": "anthropic", "model": self.model, "min_tier": 3, "seconds": 0.0, "tokens_in": None, "tokens_out": None})
        return ChatResult(generations=[ChatGeneration(message=ai)])


__all__ = ["AnthropicToolChat", "FakeToolChat", "GuardViolation", "to_anthropic", "HumanMessage"]
