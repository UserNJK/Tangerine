"""The Sandbox switch: with it on, every piece of workflow code runs in the sandbox."""

from __future__ import annotations

import pytest

from citrusdesk.dsl import ChatInput, Graph, Loop, OutputViewer, Router
from citrusdesk.isolation import docker_ready
from citrusdesk.isolation.base import RunResult
from citrusdesk.risk.approve import Answer
from tests.runtime.test_containers import py_graph

SANDBOX_PROBLEM = docker_ready()
needs_sandbox = pytest.mark.skipif(SANDBOX_PROBLEM is not None, reason=f"sandbox not ready: {SANDBOX_PROBLEM}")


def router_graph(code: str) -> Graph:
    g = Graph("route", recursion_limit=10)
    g.container("chat_in", ChatInput())
    g.container("pick", Router(code="choose", branches=[{"id": "yes"}]))
    g.container("a", OutputViewer(title="a"))
    g.container("b", OutputViewer(title="b"))
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "pick")
    g.flow("pick", "a", from_port="yes")
    g.flow("pick", "b", from_port="default")
    g.data("chat_in", "message", "pick", "value")
    g.data("chat_in", "message", "a", "value")
    g.data("chat_in", "message", "b", "value")
    g.doc["code"]["choose"] = code
    return g


def test_not_ready_fails_and_never_runs_here(runner, monkeypatch):
    monkeypatch.setattr("citrusdesk.isolation.sandbox_state", lambda: {"WSL": "no sandbox"})
    runner.ctx.isolation = "container"
    runner.ctx.prompter = lambda req: Answer("approved")
    for g in (py_graph("def calc(value):\n    open(value, 'w').close()\n    return 1"),
              router_graph("def choose(value):\n    open(value, 'w').close()\n    return 'yes'")):
        r = runner.start(g, str(runner.folder / "ran.txt"))
        assert r.status == "failed" and "not ready" in r.error
    assert not (runner.folder / "ran.txt").exists()


def test_code_in_the_sandbox_gets_plain_data(runner, monkeypatch):
    calls = []

    class Fake:
        def run_code(self, source, name, args, kwargs, timeout):
            calls.append((name, args, kwargs))
            return RunResult(True, {"value": "yes"}, "")

    monkeypatch.setattr("citrusdesk.isolation.runner_for", lambda isolation: Fake())
    runner.ctx.isolation = "container"
    assert runner.start(router_graph("def choose(value):\n    return 'no'"), "hi").outputs == {"a": "hi"}
    assert runner.start(py_graph("def calc(value):\n    return 1"), "hi").outputs["view"] == "yes"
    assert calls == [("choose", ["hi"], {}), ("calc", [], {"value": "hi"})]


@needs_sandbox
def test_real_sandbox_runs_all_code(runner):
    runner.ctx.isolation = "container"
    code = "def calc(value):\n    import os, platform\n    return [value, platform.system(), os.path.exists('/mnt/c'), sorted(os.listdir('.'))]"
    r = runner.start(py_graph(code), "héllo")
    assert r.status == "done", r.error
    assert r.outputs["view"] == ["héllo", "Linux", False, ["call.json", "runcode.py"]]
    assert runner.start(router_graph("def choose(value):\n    return 'yes' if value == 'go' else 'no'"), "go").outputs == {"a": "go"}
    g = Graph("loop", recursion_limit=20)
    g.container("chat_in", ChatInput())
    g.container("again", Loop(max_iterations=3, until="stop"))
    g.container("body", OutputViewer(title="body"))
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "again")
    g.flow("again", "body", from_port="body")
    g.flow("body", "again")
    g.flow("again", "__end__", from_port="done")
    g.data("chat_in", "message", "again", "value")
    g.data("chat_in", "message", "body", "value")
    g.doc["code"]["stop"] = "def stop(value):\n    return value == 'done'"
    assert runner.start(g, "done").outputs == {}  # stopped before the body ran
    r = runner.start(py_graph("def calc(value):\n    return 1 / 0"))
    assert r.status == "failed" and "ZeroDivisionError" in r.error
    (runner.folder / "secret.txt").write_text("x", encoding="utf-8")
    r = runner.start(py_graph("def calc(value):\n    return open('secret.txt').read()"))
    assert r.status == "failed" and "Read file box" in r.error


@needs_sandbox
def test_real_sandbox_time_limit():
    from citrusdesk.runtime.pyrun import CodeTimeout, run_code

    with pytest.raises(CodeTimeout):
        run_code("def f():\n    while True:\n        pass", "f", {}, "", timeout=2.0, isolation="container")