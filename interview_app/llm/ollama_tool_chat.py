"""도구 호출(tool use)이 되는 온프레미스 채팅 모델 (LangChain BaseChatModel) — affect_agent용 (FR-04b, DB 0031).

- Ollama `/api/chat`의 `tools`를 직접 부른다(langchain-ollama를 새로 설치하지 않는다). 항상 온프레미스(OLLAMA_HOST)로만 간다 — 외부 전송 경로가 없다.
- temperature 0, qwen3 계열은 think 끄기(OllamaProvider와 같은 규칙).
- 실패·시간 초과는 LLMError(호출한 쪽이 '수치만'으로 대신 처리).
- 시험은 httpx.Client(transport=MockTransport)나 FakeToolChat을 넣는다.
"""
from __future__ import annotations

import json
import os
import uuid
from typing import Any

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ConfigDict, Field

from interview_app.llm.providers import LLMError


def to_ollama(messages: list[BaseMessage]) -> list[dict]:
    """LangChain 메시지 → Ollama messages."""
    out: list[dict] = []
    for m in messages:
        if isinstance(m, SystemMessage):
            out.append({"role": "system", "content": str(m.content)})
        elif isinstance(m, HumanMessage):
            out.append({"role": "user", "content": str(m.content)})
        elif isinstance(m, AIMessage):
            d: dict = {"role": "assistant", "content": str(m.content or "")}
            if m.tool_calls:
                d["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["args"]}} for c in m.tool_calls]
            out.append(d)
        elif isinstance(m, ToolMessage):
            out.append({"role": "tool", "tool_name": m.name or "", "content": str(m.content)})
    return out


class OllamaToolChat(BaseChatModel):
    model: str
    host: str = Field(default_factory=lambda: os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/"))
    max_tokens: int = 600
    num_ctx: int = 8192
    client: Any = None                                              # httpx.Client (없으면 만든다)
    tool_specs: list[dict] = Field(default_factory=list)
    model_config = ConfigDict(arbitrary_types_allowed=True)

    @property
    def _llm_type(self) -> str:
        return "ollama-tool-chat"

    def bind_tools(self, tools, **kwargs):                          # noqa: ANN001
        return self.model_copy(update={"tool_specs": [convert_to_openai_tool(t) for t in tools]})

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        body: dict = {"model": self.model, "stream": False, "messages": to_ollama(messages),
                      "options": {"temperature": 0, "num_ctx": self.num_ctx, "num_predict": self.max_tokens}}
        if self.tool_specs:
            body["tools"] = self.tool_specs
        if "qwen3" in self.model:
            body["think"] = False
        client = self.client or httpx.Client(timeout=300.0)
        try:
            r = client.post(f"{self.host}/api/chat", json=body)
        except httpx.HTTPError as e:
            raise LLMError(f"Ollama 연결 실패({self.host}): {type(e).__name__}") from None
        if r.status_code != 200:
            raise LLMError(f"Ollama 오류 {r.status_code} (모델 '{self.model}'이 ollama list에 있는지 확인)")
        data = r.json()
        msg = data.get("message") or {}
        calls = []
        for c in msg.get("tool_calls") or []:
            f = c.get("function") or {}
            args = f.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            calls.append({"name": f.get("name", ""), "args": args, "id": c.get("id") or f"call_{uuid.uuid4().hex[:8]}", "type": "tool_call"})
        tin, tout = data.get("prompt_eval_count"), data.get("eval_count")
        ai = AIMessage(content=msg.get("content") or "", tool_calls=calls,
                       usage_metadata={"input_tokens": tin or 0, "output_tokens": tout or 0, "total_tokens": (tin or 0) + (tout or 0)})
        return ChatResult(generations=[ChatGeneration(message=ai)])


__all__ = ["OllamaToolChat", "to_ollama"]
