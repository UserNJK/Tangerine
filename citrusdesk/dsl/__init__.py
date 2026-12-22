"""The Python view of a graph.

A graph file looks like this:

    from citrusdesk.dsl import *

    GENERATED_FROM = "3f2a9c0d1e4b5a67"

    g = Graph("triage", recursion_limit=50)

    g.container("agent1", Agent(system_prompt="Sort the mail."), v=1)
    g.container("llm1", ChatLLM(), v=1)

    g.flow("__start__", "agent1")
    g.slot("llm1", "agent1", "model")

    @g.code
    def pick(value):
        return "b_spam" if "win" in value else "default"

    LAYOUT = {"collapsed": [], "pos": {"agent1": [320, 80]}, "viewport": [0.0, 0.0, 1.0]}

CitrusDesk reads these files with `citrusdesk.dsl.importer`, which parses them and
never runs them. This module only exists so the file is also valid Python that
editors understand. Running it builds the same plain data the importer does.
"""

from __future__ import annotations

import inspect
import textwrap
from collections.abc import Callable
from typing import Any

from citrusdesk.graph.registry import (  # noqa: F401  (re-exported DSL names)
    Agent,
    ChatInput,
    ChatLLM,
    ContainerType,
    Embedding,
    ExploitDetector,
    FileRead,
    FileWrite,
    HTTPRequest,
    HumanApproval,
    Join,
    Loop,
    MCPServer,
    MetricLogger,
    OutputViewer,
    PromptTemplate,
    Python,
    RoEChecker,
    RoECompare,
    RoEFormula,
    RoETask,
    Router,
    VectorStore,
)

__all__ = [
    "Graph", "Agent", "ChatInput", "ChatLLM", "Embedding", "FileRead", "FileWrite",
    "HTTPRequest", "HumanApproval", "Join", "Loop", "MCPServer", "MetricLogger", "OutputViewer",
    "PromptTemplate", "Python", "Router", "VectorStore",
    "RoETask", "RoEChecker", "ExploitDetector", "RoEFormula", "RoECompare",
]


class Graph:
    """Collects containers, edges and code into plain graph data."""

    def __init__(self, id: str, recursion_limit: int):
        self.doc: dict[str, Any] = {
            "schema": "citrusdesk.graph/v1",
            "graph": {"id": id, "recursion_limit": recursion_limit},
            "containers": [],
            "edges": [],
            "code": {},
        }

    def container(self, id: str, spec: ContainerType, v: int | None = None) -> None:
        self.doc["containers"].append({
            "id": id,
            "type": spec.type_id,
            "v": v or spec.version,
            "config": spec.model_dump(mode="json", exclude_defaults=True),
        })

    def flow(self, src: str, dst: str, from_port: str = "out", to_port: str = "in") -> None:
        self.doc["edges"].append({"kind": "flow", "from": [src, from_port], "to": [dst, to_port]})

    def data(self, src: str, src_port: str, dst: str, dst_port: str) -> None:
        self.doc["edges"].append({"kind": "data", "from": [src, src_port], "to": [dst, dst_port]})

    def slot(self, src: str, dst: str, slot: str, approval: str | None = None) -> None:
        edge: dict[str, Any] = {"kind": "slot", "from": [src, slot], "to": [dst, slot]}
        if approval is not None:
            edge["approval"] = approval
        self.doc["edges"].append(edge)

    def code(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        source = textwrap.dedent(inspect.getsource(fn))
        lines = source.split("\n")
        while lines and lines[0].lstrip().startswith("@"):
            lines.pop(0)
        self.doc["code"][fn.__name__] = "\n".join(lines).rstrip("\n")
        return fn
