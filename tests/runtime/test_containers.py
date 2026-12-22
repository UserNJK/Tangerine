"""Phase 4 containers: Python, Metric Logger, Vector Store, Embedding, HTTP, MCP, credentials."""

from __future__ import annotations

import csv
import http.server
import json
import os
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

from citrusdesk import credentials
from citrusdesk.dsl import (
    Agent,
    ChatInput,
    ChatLLM,
    Embedding,
    Graph,
    HTTPRequest,
    MCPServer,
    MetricLogger,
    OutputViewer,
    PromptTemplate,
    Python,
    VectorStore,
)
from citrusdesk.graph.errors import GraphError
from citrusdesk.graph.validate import load
from citrusdesk.risk.approve import Answer
from citrusdesk.risk.audit import read
from tests.runtime.fakes import FakeEmbeddings, call_tools

# eval() scans as high risk but is harmless with the inputs used here.
RISKY_CODE = "def calc(value):\n    return eval(value)"


@pytest.fixture
def fake_embed(runner):
    runner.ctx.embed_factory = lambda model: FakeEmbeddings()
    return runner


def py_graph(code: str, inputs=("value",), outputs=("result",)) -> Graph:
    g = Graph("py", recursion_limit=10)
    g.container("chat_in", ChatInput())
    g.container("calc", Python(code="calc", inputs=list(inputs), outputs=list(outputs)))
    g.container("view", OutputViewer())
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "calc")
    g.flow("calc", "view")
    g.data("chat_in", "message", "calc", "value")
    g.data("calc", outputs[0], "view", "value")
    g.doc["code"]["calc"] = code
    return g


# ---------------------------------------------------------------- Python


def test_python_runs_in_another_process(runner):
    g = py_graph("def calc(value):\n    import os\n    return [value.upper(), os.getpid()]")
    r = runner.start(g, "abc")
    assert r.status == "done", r.error
    word, pid = r.outputs["view"]
    assert word == "ABC"
    assert pid != os.getpid()


def test_python_risky_code_needs_approval(runner):
    with pytest.raises(GraphError, match="not approved"):
        runner.start(py_graph(RISKY_CODE), "1+1")
    assert any(e["event"] == "risk_check" and e["result"] in ("high", "critical")
               for e in read(runner.folder / "audit.jsonl"))


def test_python_approved_by_a_person(runner):
    runner.ctx.prompter = lambda req: Answer("approved")
    r = runner.start(py_graph(RISKY_CODE), "2+3")
    assert r.status == "done", r.error
    assert r.outputs["view"] == 5


def test_python_timeout(runner, monkeypatch):
    import citrusdesk.runtime.pyrun as pyrun

    monkeypatch.setattr(pyrun.run_code, "__defaults__", (2.0,))
    r = runner.start(py_graph("def calc(value):\n    while True:\n        pass"))
    assert r.status == "failed" and "longer than" in r.error


def test_python_many_outputs(runner):
    r = runner.start(py_graph("def calc(value):\n    return {'a': 1, 'b': 2}", outputs=("a", "b")))
    assert r.outputs["view"] == 1


# ---------------------------------------------------------------- metrics


@pytest.mark.parametrize("target", ["sqlite", "csv"])
def test_metric_logger(runner, target):
    g = py_graph("def calc(value):\n    return {'score': 0.5, 'steps': 3}")
    g.container("log", MetricLogger(target=target, path=f"m.{target}", run_name="t"))
    g.flow("calc", "log")
    g.data("calc", "result", "log", "metrics")
    assert runner.start(g).status == "done"
    path = runner.folder / f"m.{target}"
    if target == "csv":
        with path.open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    else:
        db = sqlite3.connect(path)
        rows = [dict(zip(["run_name", "run_id", "time", "key", "value"], r, strict=True))
                for r in db.execute("select * from metrics")]
        db.close()
    assert {r["key"]: json.loads(r["value"]) for r in rows} == {"score": 0.5, "steps": 3}


# ---------------------------------------------------------------- vectors and embeddings


def test_vector_store_insert_then_query(fake_embed):
    runner = fake_embed
    g = Graph("vec", recursion_limit=10)
    g.container("chat_in", ChatInput())
    g.container("docs", Python(code="docs", outputs=["result"]))
    g.container("store", VectorStore(top_k=1))
    g.container("view", OutputViewer())
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "docs")
    g.flow("docs", "store")
    g.flow("store", "view")
    g.data("docs", "result", "store", "documents")
    g.data("docs", "result", "store", "query")  # a list on a text port: joined into one query
    g.data("store", "results", "view", "value")
    g.doc["code"]["docs"] = "def docs(value):\n    return ['the sky is blue']"
    r = runner.start(g)
    assert r.status == "done", r.error
    assert r.outputs["view"] == [{"text": "the sky is blue", "score": 1.0}]
    assert (runner.folder / ".citrusdesk" / "vectors" / "default.json").exists()


def test_vector_store_v1_migrates_to_lancedb():
    data = {"schema": "citrusdesk.graph/v1", "graph": {"id": "g", "recursion_limit": 5},
            "containers": [{"id": "s", "type": "data.vector_store", "v": 1, "config": {}}]}
    doc = load(data)
    assert doc.containers[0].v == 2 and doc.containers[0].config == {"backend": "lancedb"}


def test_embedding_node(fake_embed):
    runner = fake_embed
    g = Graph("emb", recursion_limit=10)
    g.container("chat_in", ChatInput())
    g.container("text", PromptTemplate(template="hi"))
    g.container("emb", Embedding())
    g.container("view", OutputViewer())
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "text")
    g.flow("text", "emb")
    g.flow("emb", "view")
    g.data("text", "prompt", "emb", "text")
    g.data("emb", "vector", "view", "value")
    r = runner.start(g, "hi")
    assert len(r.outputs["view"]) == 16


# ---------------------------------------------------------------- HTTP and credentials


@pytest.fixture
def web():
    seen: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append({"auth": self.headers.get("Authorization"), "body": json.loads(body)})
            out = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/", seen
    server.shutdown()


def http_graph(url: str, **cfg) -> Graph:
    g = py_graph("def calc(value):\n    return {'q': value}")
    g.container("call", HTTPRequest(method="POST", url=url, **cfg))
    g.flow("calc", "call")
    g.data("calc", "result", "call", "body")
    return g


def test_http_with_bearer_credential(runner, web, vault):
    url, seen = web
    credentials.set("svc", "test-value")
    r = runner.start(http_graph(url, auth="bearer", credential="svc"), "x")
    assert r.status == "done", r.error
    assert seen == [{"auth": "Bearer test-value", "body": {"q": "x"}}]
    uses = [e for e in read(runner.folder / "audit.jsonl") if e["event"] == "credential_use"]
    assert uses and uses[0]["name"] == "svc"
    assert "test-value" not in (runner.folder / "audit.jsonl").read_text()


def test_missing_credentials_are_listed(vault):
    g = http_graph("http://127.0.0.1:1/", auth="bearer", credential="nope")
    assert credentials.missing(load(g.doc)) == ["nope"]
    credentials.set("nope", "x")
    assert credentials.missing(load(g.doc)) == []


def test_missing_credential_fails_the_run(runner, vault):
    r = runner.start(http_graph("http://127.0.0.1:1/", auth="bearer", credential="nope"))
    assert r.status == "failed" and "citrusdesk credential set nope" in r.error


# ---------------------------------------------------------------- MCP


@pytest.fixture(autouse=True)
def server(tmp_path):
    """Outside the source: no server can read CitrusDesk's own folder."""
    (tmp_path / "server.py").write_bytes(Path(__file__).with_name("mcp_echo_server.py").read_bytes())
    global SERVER
    SERVER = str(tmp_path / "server.py")


def mcp_graph(allow, **cfg) -> Graph:
    g = Graph("mcp", recursion_limit=30)
    g.container("chat_in", ChatInput())
    g.container("llm", ChatLLM())
    g.container("agent1", Agent())
    g.container("echo", MCPServer(command=sys.executable, args=[SERVER], allow=allow, **cfg))
    g.container("view", OutputViewer())
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "agent1")
    g.flow("agent1", "view")
    g.data("chat_in", "message", "agent1", "input")
    g.data("agent1", "output", "view", "value")
    g.slot("llm", "agent1", "model")
    g.slot("echo", "agent1", "tools", approval="never")
    return g


def test_mcp_tool_through_an_agent(runner, vault):
    runner.ctx.prompter = lambda req: Answer("approved")  # the launch may score medium
    credentials.set("echo_token", "tok123")
    runner.responder = call_tools(("echo_shout", {"text": "hi"}), ("echo_token", {}))
    g = mcp_graph(["shout", "token"], env={"ECHO_TOKEN": "{credential}"}, credential="echo_token")
    r = runner.start(g, "go")
    assert r.status == "done", r.error
    assert "HI" in r.outputs["view"] and "tok123" in r.outputs["view"]
    assert any(e.get("tool") == "echo.launch" for e in read(runner.folder / "audit.jsonl"))


def test_mcp_allow_list_is_required(runner):
    runner.ctx.prompter = lambda req: Answer("approved")
    with pytest.raises(GraphError, match="allow list is empty"):
        runner.start(mcp_graph([]))


def test_mcp_unknown_tool_in_allow_list(runner):
    runner.ctx.prompter = lambda req: Answer("approved")
    with pytest.raises(GraphError, match="no tools named"):
        runner.start(mcp_graph(["shout", "nope"]))


def test_mcp_launch_refused(runner):
    runner.ctx.prompter = lambda req: Answer("rejected")
    g = mcp_graph(["shout"])
    g.doc["containers"] = [c for c in g.doc["containers"] if c["id"] != "echo"]
    # a nested shell scores medium, so a person is asked (and says no); it never runs
    g.container("echo", MCPServer(command="cmd", args=["/c", "echo", "hi"], allow=["shout"]))
    with pytest.raises(GraphError, match="not approved"):
        runner.start(g)
