"""Ollama chat models for ChatLLM containers, with one GPU lock per process.

The PC has one GPU. Two model calls at the same time would fight for its memory, so
every model call in CitrusDesk waits for the GPU lock first: ChatLLM nodes use
`gpu_lock()` directly, agents get `GpuLockMiddleware`.
"""

from __future__ import annotations

import asyncio
import os
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from citrusdesk.graph.registry import ChatLLM

DEFAULT_HOST = "http://127.0.0.1:11434"

_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _locks.get(loop)
    if lock is None:
        lock = _locks[loop] = asyncio.Lock()
    return lock


@asynccontextmanager
async def gpu_lock() -> AsyncIterator[None]:
    async with _lock():
        yield


class GpuLockMiddleware(AgentMiddleware):
    """Holds the GPU lock while an agent's model call runs (tools run without it)."""

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        async with gpu_lock():
            return await handler(request)


def host() -> str:
    """Ollama address. Only a local address is accepted: no remote model servers."""
    value = os.environ.get("OLLAMA_HOST", DEFAULT_HOST)
    if not value.startswith("http"):
        value = "http://" + value
    from urllib.parse import urlparse

    name = urlparse(value).hostname or ""
    if name not in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        raise ValueError(f"OLLAMA_HOST must be this PC (127.0.0.1), not {name!r}")
    return value.replace("0.0.0.0", "127.0.0.1")


def problem(model: str = "qwen2.5:7b") -> str | None:
    """None if Ollama answers and has the model, else what to do."""
    import httpx

    try:
        with httpx.Client(timeout=3, trust_env=False) as client:
            models = client.get(host().rstrip("/") + "/api/tags").raise_for_status().json()["models"]
        return None if any(m["name"] == model for m in models) else f"Starter model missing. Download {model} in Ollama."
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return "Cannot reach the local model. Open Ollama and check again."


def embeddings(model: str) -> Embeddings:
    from langchain_ollama import OllamaEmbeddings

    return OllamaEmbeddings(model=model, base_url=host())


def chat_model(cfg: ChatLLM) -> BaseChatModel:
    if cfg.backend != "local":
        raise ValueError("the Colab backend is not available yet (phase 11)")
    from langchain_ollama import ChatOllama

    kwargs: dict[str, Any] = {"model": cfg.model, "temperature": cfg.temperature, "base_url": host()}
    if cfg.json_mode:
        kwargs["format"] = "json"
    return ChatOllama(**kwargs)
