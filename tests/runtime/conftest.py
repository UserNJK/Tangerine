from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import keyring
import pytest
from keyring.backend import KeyringBackend

from citrusdesk.dsl import Graph
from citrusdesk.graph.validate import load
from citrusdesk.risk.audit import AuditLog
from citrusdesk.runtime.context import RunContext
from citrusdesk.runtime.run import RunResult, run_graph
from tests.runtime.fakes import FakeModel, echo


class Runner:
    """Runs graphs in a temp folder with a fake model, collecting events."""

    def __init__(self, folder: Path, responder: Any = None):
        self.folder = folder
        self.responder = responder or echo()
        self.delay = 0.0
        self.events: list[dict[str, Any]] = []
        self.ctx = RunContext(folder=folder, audit=AuditLog(folder / "audit.jsonl"),
                              model_factory=lambda cfg: FakeModel(responder=self.responder, delay=self.delay))

    def start(self, g: Graph, text: str = "hi", **kw: Any) -> RunResult:
        return asyncio.run(run_graph(load(g.doc), self.ctx, db=self.folder / "runs.sqlite", input=text,
                                     on_event=self.events.append, **kw))

    def resume(self, g: Graph, result: RunResult, answer: Any) -> RunResult:
        return asyncio.run(run_graph(load(g.doc), self.ctx, db=self.folder / "runs.sqlite", resume=answer,
                                     thread_id=result.thread_id, on_event=self.events.append))

    def node_runs(self, node: str) -> int:
        return sum(1 for e in self.events if e["mode"] == "updates" and not e["path"] and node in e["updates"])


@pytest.fixture
def runner(tmp_path: Path) -> Runner:
    return Runner(tmp_path)


class MemoryKeyring(KeyringBackend):
    """Stands in for Windows Credential Manager, so tests never touch real secrets."""

    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


@pytest.fixture
def vault():
    old = keyring.get_keyring()
    kr = MemoryKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(old)
