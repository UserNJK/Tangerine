"""One test per runtime trap, plus the basics around them."""

from __future__ import annotations

import pytest

from citrusdesk.dsl import (
    Agent,
    ChatInput,
    ChatLLM,
    FileRead,
    FileWrite,
    Graph,
    HumanApproval,
    Join,
    Loop,
    OutputViewer,
    PromptTemplate,
    Router,
)
from citrusdesk.graph.errors import GraphError
from citrusdesk.graph.registry import Branch, HTTPRequest
from citrusdesk.risk.audit import read, verify
from tests.runtime.fakes import call_tools


def chat_graph() -> Graph:
    g = Graph("chat", recursion_limit=25)
    g.container("chat_in", ChatInput())
    g.container("llm", ChatLLM())
    g.container("view", OutputViewer())
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "llm")
    g.flow("llm", "view")
    g.data("chat_in", "message", "llm", "prompt")
    g.data("llm", "reply", "view", "value")
    return g


def test_strict_checkpoints_are_on():
    import citrusdesk.runtime.run  # noqa: F401  (imports LangGraph through CitrusDesk)
    from langgraph.checkpoint.serde import _msgpack

    assert _msgpack.STRICT_MSGPACK_ENABLED is True


def test_simple_run_streams_all_three_modes(runner):
    r = runner.start(chat_graph(), "hello")
    assert r.status == "done", r.error
    assert r.outputs == {"view": "echo: hello"}
    modes = {e["mode"] for e in runner.events}
    assert {"updates", "messages", "custom", "run"} <= modes
    assert any(e["mode"] == "custom" and e["data"]["container"] == "view" for e in runner.events)


# ---------------------------------------------------------------- fan-in


def _uneven(join: bool) -> Graph:
    g = Graph("fanin", recursion_limit=25)
    for cid, text in (("a", "A"), ("a2", "A2"), ("b", "B")):
        g.container(cid, PromptTemplate(template=text))
    g.container("view", OutputViewer())
    g.flow("__start__", "a")
    g.flow("a", "a2")
    g.flow("__start__", "b")
    if join:
        g.container("j", Join())
        g.flow("a2", "j")
        g.flow("b", "j")
        g.flow("j", "view")
    else:
        g.flow("a2", "view")
        g.flow("b", "view")
    g.data("a2", "prompt", "view", "value")
    g.data("b", "prompt", "view", "value")
    return g


def test_without_join_fan_in_runs_twice(runner):
    """The trap: a container with two flow inputs runs once per input."""
    assert runner.start(_uneven(join=False)).status == "done"
    assert runner.node_runs("view") == 2


def test_join_waits_for_all_inputs(runner):
    r = runner.start(_uneven(join=True))
    assert r.status == "done"
    assert runner.node_runs("view") == 1
    assert r.outputs["view"] == ["A2", "B"]


def test_join_rejects_branch_inputs(runner):
    g = Graph("bad", recursion_limit=10)
    g.container("r", Router(branches=[Branch(id="x")]))
    g.container("p", PromptTemplate(template="p"))
    g.container("j", Join())
    g.flow("__start__", "r")
    g.flow("__start__", "p")
    g.flow("r", "j", from_port="x")
    g.flow("p", "j")
    with pytest.raises(GraphError, match="Join"):
        runner.start(g)


# ---------------------------------------------------------------- reducers


def test_parallel_writes_to_shared_keys(runner):
    g = Graph("par", recursion_limit=25)
    g.container("chat_in", ChatInput())
    g.flow("__start__", "chat_in")
    for n in ("l1", "l2"):
        g.container(n, ChatLLM())
        g.container(f"v{n}", OutputViewer())
        g.flow("chat_in", n)
        g.flow(n, f"v{n}")
        g.data(n, "reply", f"v{n}", "value")
    r = runner.start(g, "x")
    assert r.status == "done", r.error
    assert set(r.outputs) == {"vl1", "vl2"}  # __outputs__ merged, not overwritten
    assert len(r.state["messages"]) == 3  # input + two replies, both kept


# ---------------------------------------------------------------- cycles


def test_loop_runs_body_max_times(runner):
    g = Graph("loop", recursion_limit=50)
    g.container("loop", Loop(max_iterations=3))
    g.container("body", PromptTemplate(template="step"))
    g.container("view", OutputViewer())
    g.flow("__start__", "loop")
    g.flow("loop", "body", from_port="body")
    g.flow("body", "loop")
    g.flow("loop", "view", from_port="done")
    r = runner.start(g)
    assert r.status == "done", r.error
    assert runner.node_runs("body") == 3
    assert runner.node_runs("view") == 1


def test_loop_until_code(runner):
    g = Graph("until", recursion_limit=50)
    g.container("chat_in", ChatInput())
    g.container("loop", Loop(max_iterations=9, until="stop"))
    g.container("body", PromptTemplate(template="b"))
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "loop")
    g.flow("loop", "body", from_port="body")
    g.flow("body", "loop")
    g.flow("loop", "__end__", from_port="done")
    g.data("chat_in", "message", "loop", "value")
    g.doc["code"]["stop"] = "def stop(value):\n    return True"
    assert runner.start(g).status == "done"
    assert runner.node_runs("body") == 0


def test_recursion_limit_stops_a_runaway_cycle(runner):
    g = Graph("runaway", recursion_limit=6)
    g.container("r", Router(code="pick", branches=[Branch(id="again")]))
    g.container("body", PromptTemplate(template="b"))
    g.flow("__start__", "r")
    g.flow("r", "body", from_port="again")
    g.flow("body", "r")
    g.flow("r", "__end__", from_port="default")
    g.doc["code"]["pick"] = "def pick(value):\n    return 'again'"
    r = runner.start(g)
    assert r.status == "failed"
    assert "recursion_limit" in r.error


def test_risky_router_code_is_refused_without_a_person(runner):
    g = Graph("risky", recursion_limit=6)
    g.container("r", Router(code="pick"))
    g.flow("__start__", "r")
    g.flow("r", "__end__", from_port="default")
    g.doc["code"]["pick"] = "def pick(value):\n    import os\n    os.system('del x')\n    return 'x'"
    with pytest.raises(GraphError, match="not approved"):
        runner.start(g)


# ---------------------------------------------------------------- resume does not repeat side effects


def approval_graph() -> Graph:
    g = Graph("appr", recursion_limit=25)
    g.container("chat_in", ChatInput())
    g.container("ok", HumanApproval(prompt="Write it?"))
    g.container("write", FileWrite(path="log.txt", mode="append"))
    g.container("no", OutputViewer(title="rejected"))
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "ok")
    g.flow("ok", "write", from_port="approved")
    g.flow("ok", "no", from_port="rejected")
    g.data("chat_in", "message", "ok", "proposal")
    g.data("ok", "decision", "write", "content")
    return g


def test_approval_pauses_then_side_effect_runs_once(runner, tmp_path):
    g = approval_graph()
    r = runner.start(g, "line")
    assert r.status == "waiting"
    assert r.interrupts[0]["value"]["prompt"] == "Write it?"
    assert not (tmp_path / "log.txt").exists()
    r = runner.resume(g, r, "approved")
    assert r.status == "done", r.error
    assert (tmp_path / "log.txt").read_text().count("line") == 1
    assert runner.node_runs("chat_in") == 1  # nodes before the pause did not run again
    approvals = [e for e in read(tmp_path / "audit.jsonl") if e["event"] == "approval"]
    assert [a["result"] for a in approvals] == ["approved"]
    assert verify(tmp_path / "audit.jsonl") == []


def test_approval_rejected_skips_side_effect(runner, tmp_path):
    g = approval_graph()
    r = runner.resume(g, runner.start(g, "line"), {"decision": "rejected"})
    assert r.status == "done"
    assert not (tmp_path / "log.txt").exists()
    assert "no" in r.outputs


def test_approval_edit(runner, tmp_path):
    g = approval_graph()
    r = runner.resume(g, runner.start(g, "line"), {"decision": "edited", "value": "changed"})
    assert r.status == "done"
    assert "changed" in (tmp_path / "log.txt").read_text()


def agent_graph(approval: str | None, *calls) -> tuple[Graph, object]:
    g = Graph("agent", recursion_limit=40)
    g.container("chat_in", ChatInput())
    g.container("llm", ChatLLM())
    g.container("agent1", Agent(system_prompt="Use tools."))
    g.container("save", FileWrite(path="notes.txt", mode="append"))
    g.container("read", FileRead())
    g.container("view", OutputViewer())
    g.flow("__start__", "chat_in")
    g.flow("chat_in", "agent1")
    g.flow("agent1", "view")
    g.data("chat_in", "message", "agent1", "input")
    g.data("agent1", "output", "view", "value")
    g.slot("llm", "agent1", "model")
    g.slot("save", "agent1", "tools", approval=approval)
    g.slot("read", "agent1", "tools")
    return g, call_tools(*calls)


def test_resumed_tool_approval_does_not_repeat_its_side_effect(runner, tmp_path):
    g, runner.responder = agent_graph("always", ("save", {"content": "note\n"}))
    r = runner.start(g, "save a note")
    assert r.status == "waiting"
    req = r.interrupts[0]["value"]
    assert req["type"] == "tool_approval" and req["tool"] == "agent1.save"
    assert not (tmp_path / "notes.txt").exists()
    r = runner.resume(g, r, "approved")
    assert r.status == "done", r.error
    assert (tmp_path / "notes.txt").read_text() == "note\n"  # once, not twice
    assert r.outputs["view"].startswith("done")


def test_rejected_tool_call_does_not_run(runner, tmp_path):
    g, runner.responder = agent_graph("always", ("save", {"content": "note\n"}))
    r = runner.resume(g, runner.start(g, "x"), "rejected")
    assert r.status == "done"
    assert not (tmp_path / "notes.txt").exists()
    assert "rejected" in r.outputs["view"]


def test_low_risk_tool_runs_without_asking(runner, tmp_path):
    (tmp_path / "a.txt").write_text("secret plan")
    g, runner.responder = agent_graph(None, ("read", {"path": "a.txt"}))
    r = runner.start(g, "read it")
    assert r.status == "done", r.error
    assert "secret plan" in r.outputs["view"]


def test_two_tool_calls_two_approvals(runner, tmp_path):
    g, runner.responder = agent_graph("always", ("save", {"content": "1\n"}), ("save", {"content": "2\n"}))
    r = runner.start(g, "x")
    assert r.status == "waiting" and len(r.interrupts) == 2
    answers = {i["id"]: ("approved" if i["value"]["summary"].find("1") >= 0 else "rejected") for i in r.interrupts}
    r = runner.resume(g, r, answers)
    assert r.status == "done", r.error
    assert (tmp_path / "notes.txt").read_text() == "1\n"


def test_tool_cannot_write_outside_the_folder(runner, tmp_path):
    g, runner.responder = agent_graph("never", ("save", {"content": "x", "path": "..\\escape.txt"}))
    # a fixed path in the config wins; use an unfixed FileWrite instead
    g.doc["containers"] = [c for c in g.doc["containers"] if c["id"] != "save"]
    g.container("save", FileWrite())
    r = runner.start(g, "x")
    assert r.status == "done", r.error
    assert not (tmp_path.parent / "escape.txt").exists()
    assert "outside the workspace folder" in r.outputs["view"]


# ---------------------------------------------------------------- budgets and limits


def test_time_budget(runner):
    runner.delay = 2.0
    r = runner.start(chat_graph(), "slow", time_budget=0.3)
    assert r.status == "failed" and "time budget" in r.error


def test_http_refuses_non_web_urls(runner):
    g = Graph("http", recursion_limit=5)
    g.container("h", HTTPRequest(url="file:///C:/Windows/win.ini"))
    g.flow("__start__", "h")
    r = runner.start(g)
    assert r.status == "failed" and "only http and https" in r.error
