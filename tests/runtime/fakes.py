"""A scripted chat model for runtime tests: no Ollama, same answer every time.

The reply depends only on the messages it is given, so a resumed run (which builds
a new model) gets the same answers as the first try.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class FakeModel(BaseChatModel):
    responder: Callable[[list[BaseMessage]], AIMessage]
    delay: float = 0.0

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools: Any, **kwargs: Any) -> FakeModel:
        return self

    def _generate(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kw: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self.responder(messages))])

    async def _agenerate(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kw: Any) -> ChatResult:
        if self.delay:
            await asyncio.sleep(self.delay)
        return self._generate(messages)


class FakeEmbeddings(Embeddings):
    """Same text, same 16-number vector (from a hash). No numpy, no Ollama."""

    def _vec(self, text: str) -> list[float]:
        return [b / 255 for b in hashlib.sha256(text.encode()).digest()[:16]]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


def echo(prefix: str = "echo: ") -> Callable[[list[BaseMessage]], AIMessage]:
    def respond(messages: list[BaseMessage]) -> AIMessage:
        return AIMessage(prefix + (messages[-1].text if messages else ""))
    return respond


def call_tools(*calls: tuple[str, dict[str, Any]], final: str = "done") -> Callable[[list[BaseMessage]], AIMessage]:
    """First answer: call the tools. After the tool results come back: `final` + results."""
    def respond(messages: list[BaseMessage]) -> AIMessage:
        if messages and isinstance(messages[-1], ToolMessage):
            results = [m.text for m in messages if isinstance(m, ToolMessage)]
            return AIMessage(final + " | " + " | ".join(results))
        return AIMessage("", tool_calls=[{"name": n, "args": a, "id": f"call_{i}", "type": "tool_call"}
                                         for i, (n, a) in enumerate(calls)])
    return respond
