"""End-to-end on the real local model. Slow; runs only with CITRUSDESK_OLLAMA_TESTS=1.

    $env:CITRUSDESK_OLLAMA_TESTS = "1"; pytest tests/runtime/test_e2e_ollama.py
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from citrusdesk.graph.validate import load_json
from citrusdesk.risk.audit import AuditLog, read
from citrusdesk.runtime.context import RunContext
from citrusdesk.runtime.run import run_graph

pytestmark = pytest.mark.skipif(os.environ.get("CITRUSDESK_OLLAMA_TESTS") != "1",
                                reason="needs Ollama with qwen2.5:7b; set CITRUSDESK_OLLAMA_TESTS=1")

EXAMPLE = Path(__file__).parents[2] / "examples" / "read_file_agent.citrusdesk.json"


def test_agent_reads_a_file_with_qwen(tmp_path):
    (tmp_path / "notes.txt").write_text("The secret word is marmalade.\n", encoding="utf-8")
    doc = load_json(EXAMPLE.read_text(encoding="utf-8"))
    ctx = RunContext(folder=tmp_path, audit=AuditLog(tmp_path / "audit.jsonl"))
    result = asyncio.run(run_graph(doc, ctx, db=tmp_path / "runs.sqlite",
                                   input="What is the secret word in notes.txt?", time_budget=600))
    assert result.status == "done", result.error
    assert "marmalade" in result.outputs["view"].lower()
    tool_uses = [e for e in read(tmp_path / "audit.jsonl") if e.get("tool") == "agent1.read_notes"]
    assert tool_uses, "the model answered without reading the file"
