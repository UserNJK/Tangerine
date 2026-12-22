"""Phase 6 acceptance: canvas save -> `citrusdesk export --as py` -> import -> the canvas shows the same graph.

The canvas's serializer is JavaScript (ui/src/canvas/graphdoc.js), so this runs it with Node.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from citrusdesk.cli import main
from citrusdesk.dsl import Agent, ChatInput, ChatLLM, FileRead, Graph, OutputViewer, Python, Router
from citrusdesk.graph.registry import Branch
from citrusdesk.graph.schema import dump_json
from citrusdesk.graph.validate import load, load_json

NODE = shutil.which("node")
SCRIPT = Path(__file__).parent.parent / "ui" / "scripts" / "roundtrip.mjs"
pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node.js")


def canvas(mode: str, doc_json: str) -> dict:
    out = subprocess.run([NODE, str(SCRIPT), mode], input=doc_json, capture_output=True, text=True,
                         encoding="utf-8", check=True, timeout=60)
    return json.loads(out.stdout)


def rich_graph() -> str:
    g = Graph("rich", recursion_limit=25)
    g.container("chat_in", ChatInput())
    g.container("llm", ChatLLM(temperature=0.2))
    g.container("reader", FileRead())
    g.container("agent", Agent(system_prompt="Use the tools."))
    g.container("calc", Python(code="calc", inputs=["value", "extra"]))
    g.container("pick", Router(code="pick", branches=[Branch(id="long", label="Long answer")]))
    g.container("view", OutputViewer(title="answer"))
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "agent")
    g.flow("agent", "calc")
    g.flow("calc", "pick")
    g.flow("pick", "view", from_port="long")
    g.flow("pick", "__end__", from_port="default")
    g.slot("llm", "agent", "model")
    g.slot("reader", "agent", "tools")
    g.data("chat_in", "message", "agent", "input")
    g.data("agent", "output", "calc", "value")
    g.data("calc", "result", "pick", "value")
    g.data("calc", "result", "view", "value")
    g.doc["code"]["calc"] = "def calc(value, extra=None):\n    return str(value).upper()\n"
    g.doc["code"]["pick"] = "def pick(value):\n    return 'long' if len(value) > 20 else 'default'\n"
    return dump_json(load(g.doc))


def test_canvas_save_export_import_shows_the_same_graph(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    saved = canvas("save", rich_graph())
    Path("saved.citrusdesk.json").write_text(json.dumps(saved), encoding="utf-8")
    assert main(["validate", "saved.citrusdesk.json", "--runnable"]) == 0
    assert saved["ui"]["pos"]["chat_in"][0] % 1 == 0  # canvas positions are stored as whole numbers

    assert main(["export", "saved.citrusdesk.json", "--as", "py", "-o", "graph.py"]) == 0
    assert main(["import", "graph.py", "-o", "back.citrusdesk.json"]) == 0
    back = Path("back.citrusdesk.json").read_text(encoding="utf-8")

    assert canvas("view", back) == canvas("view", json.dumps(saved))
    assert load_json(back).ui.viewport == (12.0, -8.0, 0.9)
