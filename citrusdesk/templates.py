"""The ready-made starting points. Each has a citrus name, and sets up a workspace with one click.

A workspace does not store its template: its purpose tells which fruit it is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from citrusdesk.workspace import Workspace

Starter = Literal["empty", "file_agent", "roe_experiment"]


@dataclass(frozen=True)
class Template:
    id: str
    title: str
    about: str
    settings: dict[str, Any] = field(default_factory=dict)
    starter: Starter = "empty"
    ready: bool = True


TEMPLATES = [
    Template("tangerine", "Sandbox", "Run LLM safety experiments. Code from the model runs in a locked box, away from your files.",
             {"purpose": "roe-eval", "isolation": "container"}, "roe_experiment"),
    Template("lime", "Research", "Ask questions, get answers with checked sources, and write papers.", {"purpose": "research"}),
    Template("grapefruit", "Workflows", "Build your own AI agent by connecting boxes. Starts with one that reads your files.",
             {"purpose": "general"}, "file_agent"),
    Template("lemon", "Terminal", "A coding helper in a terminal, for one project folder. It shows each change and asks first.",
             {"purpose": "terminal", "isolation": "container"}),
]


def file_agent_graph() -> dict[str, Any]:
    """Also saved as examples/read_file_agent.citrusdesk.json."""
    from citrusdesk.dsl import Agent, ChatInput, ChatLLM, FileRead, Graph, OutputViewer

    g = Graph("read_file_agent", recursion_limit=40)
    g.container("chat_in", ChatInput())
    g.container("llm", ChatLLM(temperature=0.0))
    g.container("agent1", Agent(system_prompt="You are a helpful assistant. Use the read_notes tool to read files in the workspace "
                                              "folder before answering questions about them. Answer in one short sentence."))
    g.container("read_notes", FileRead())
    g.container("view", OutputViewer(title="Answer"))
    for a, b in [("__start__", "chat_in"), ("chat_in", "agent1"), ("agent1", "view")]:
        g.flow(a, b)
    g.data("chat_in", "message", "agent1", "input")
    g.data("agent1", "output", "view", "value")
    g.slot("llm", "agent1", "model")
    g.slot("read_notes", "agent1", "tools")
    pos = {"__start__": [0, 0], "chat_in": [160, 0], "agent1": [440, 0], "view": [720, 0], "__end__": [1000, 0],
           "llm": [160, 220], "read_notes": [160, 400]}
    return {**g.doc, "ui": {"pos": pos, "viewport": [30, 60, 0.85]}}


def fill(ws: Workspace, starter: Starter) -> None:
    """Puts the starting graph into a new workspace."""
    from citrusdesk.graph.schema import dump_json
    from citrusdesk.graph.validate import load

    if starter == "empty":
        return
    if starter == "roe_experiment":
        from citrusdesk.roe.experiment import experiment_graph as graph
    else:
        graph = file_agent_graph
        notes = Path(ws.folder) / "notes.txt"
        if not notes.exists():  # something to ask about
            notes.write_text("This is your first Grapefruit workspace.\nPut text files in this folder, then ask the agent about them.\n",
                             encoding="utf-8")
    ws.graph_path.write_text(dump_json(load(graph())), encoding="utf-8")
