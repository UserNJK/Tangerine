"""Phase 5: the desktop app's page and bridge, without opening a window."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from citrusdesk import workspace
from citrusdesk.app.app import Api, page_html
from citrusdesk.graph.schema import dump_json
from citrusdesk.graph.validate import load
from citrusdesk.risk.approve import Request
from tests.runtime.test_traps import approval_graph


def test_page_is_one_file_with_a_strict_csp():
    html = page_html()
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html)[1]
    assert "default-src 'none'" in csp
    assert "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
    assert "http" not in csp  # no remote scripts, styles or connections
    assert csp.count("'sha256-") == 2  # the one inlined script and the one style
    assert " src=" not in html and "<link" not in html  # nothing loaded from files or a server


class Pushes:
    def __init__(self):
        self.items, self.cond = [], threading.Condition()

    def __call__(self, msg):
        with self.cond:
            self.items.append(msg)
            self.cond.notify_all()

    def wait(self, kind, timeout=60):
        end = time.time() + timeout
        with self.cond:
            while True:
                found = [m for m in self.items if m["kind"] == kind]
                if found:
                    self.items = [m for m in self.items if m is not found[0]]
                    return found[0]
                assert self.cond.wait(end - time.time()), f"no {kind!r} message; got {self.items}"


@pytest.fixture
def app(tmp_path):
    ws = workspace.create("box", tmp_path / "files", base=tmp_path)
    ws.graph_path.write_text(dump_json(load(approval_graph().doc)), encoding="utf-8")
    pushes = Pushes()
    return Api(tmp_path, pushes), pushes, ws


@pytest.mark.parametrize("call", [
    lambda a: a.overview("../outside"),
    lambda a: a.readiness("url"),
    lambda a: a.stop_run(42),
    lambda a: a.metrics("../outside", "id"),
    lambda a: a.metrics("box", 1),
    lambda a: a.history("box", []),
    lambda a: a.history("../outside"),
    lambda a: a.unsaved(1),
    lambda a: a.version("extra"),
    lambda a: a.get_graph("../outside"),
    lambda a: a.get_graph(123),
    lambda a: a.start_run("box", ""),
    lambda a: a.start_run("box", 42),
    lambda a: a.start_run("box", "x" * 100_001),
    lambda a: a.resume_run("r", {"i": {"decision": "yes please"}}),
    lambda a: a.resume_run("r", {"i": {"decision": "approved", "run_this": "x"}}),
    lambda a: a.answer_prompt("p", "maybe"),
    lambda a: a.open_external("file:///C:/Windows/win.ini"),
    lambda a: a.open_external("javascript:alert(1)"),
    lambda a: a.create_workspace("../evil", {}),
    lambda a: a.create_workspace("ok", {"purpose": "roe-eval", "isolation": "folder"}),
    lambda a: a.create_workspace("ok", {"folder": "C:/Windows"}),
    lambda a: a.create_workspace("ok", {"time_budget": -5}),
    lambda a: a.create_workspace("ok", {"enabled": ["os.system"]}),
    lambda a: a.create_workspace("ok", {}, "malware"),
    lambda a: a.create_workspace("box", {}),
    lambda a: a.update_workspace_settings("box", {"purpose": "roe-eval"}),
    lambda a: a.research_start("box", "a question"),  # not a research workspace
    lambda a: a.research_start("box", "a question", "fast"),
    lambda a: a.research_start("box", "x" * 4001),
    lambda a: a.research_reports("../outside"),
    lambda a: a.research_export("box", "0" * 12, "exe"),
    lambda a: a.paper_start("box", {"topic": "x"}),  # not a research workspace
    lambda a: a.paper_edit("box", "0" * 12, "status", {}),
    lambda a: a.paper_open("box", "../../x", "pdf"),
    lambda a: a.paper_open("box", "0" * 12, "C:/Windows"),
])
def test_bad_bridge_input_is_rejected(app, call):
    with pytest.raises((ValidationError, ValueError)):
        call(app[0])


def test_private_methods_are_not_part_of_the_bridge():
    public = {n for n in dir(Api) if not n.startswith("_")}
    assert public == {"unsaved", "history", "metrics", "stop_run", "overview", "readiness", "version", "list_workspaces", "get_graph", "start_run", "resume_run",
                      "answer_prompt", "open_external", "templates", "pick_folder", "open_terminal", "paper_choices", "skills_folder", "papers", "paper", "paper_start", "paper_run",
                      "paper_edit", "paper_text", "paper_open", "catalog", "ports", "save_graph",
                      "create_workspace", "workspace_settings", "update_workspace_settings", "set_sandbox", "passkey_set", "create_passkey",
                      "research_services", "research_start", "research_reports", "research_report", "research_export", "research_library"}


def test_ports_follow_the_config(app):
    api = app[0]
    names = [p["name"] for p in api.ports("code.python", {"inputs": ["a", "b"]}) if p["direction"] == "in"]
    assert names == ["in", "a", "b"]
    with pytest.raises(ValueError, match="reserved"):
        api.ports("code.python", {"inputs": ["out"]})
    with pytest.raises(ValueError, match="unknown container type"):
        api.ports("os.system", {})
    assert "code.python" in api.catalog()["types"]


def test_save_graph_checks_before_writing(app):
    api, _, ws = app
    before = ws.graph_path.read_text(encoding="utf-8")
    bad = api.get_graph("box")
    bad["edges"].append({"kind": "data", "from": ["chat_in", "message"], "to": ["nowhere", "x"]})
    result = api.save_graph("box", bad)
    assert result["ok"] is False and result["issues"]
    assert ws.graph_path.read_text(encoding="utf-8") == before  # nothing written

    good = api.get_graph("box")
    good["ui"]["pos"] = {"__start__": [0, 0], "chat_in": [200, 0]}
    result = api.save_graph("box", good)
    assert result == {"ok": True, "not_ready": [], "missing_credentials": []}
    assert api.get_graph("box")["ui"]["pos"]["chat_in"] == [200, 0]


def test_lists_workspaces(app, tmp_path):
    assert app[0].list_workspaces() == {"home": str(tmp_path), "names": ["box"]}


def test_create_and_change_a_workspace(app, tmp_path, monkeypatch):
    monkeypatch.setattr("citrusdesk.isolation.docker_ready", lambda: "Docker is not installed")
    api = app[0]
    made = api.create_workspace("lab", {"purpose": "roe-eval", "isolation": "container", "time_budget": 600},
                                "roe_experiment")
    assert made == {"name": "lab", "folder": str((tmp_path / "lab").resolve()), "purpose": "roe-eval",
                    "isolation": "container", "time_budget": 600.0, "enabled": [],
                    "sandbox": "Docker is not installed"}
    assert api.list_workspaces()["names"] == ["box", "lab"]
    assert {c["type"] for c in api.get_graph("lab")["containers"]} >= {"roe.task", "roe.checker", "agent"}
    changed = api.update_workspace_settings("lab", {"purpose": "roe-eval", "isolation": "container",
                                                    "enabled": ["code.python"]})
    assert changed["enabled"] == ["code.python"] and changed["time_budget"] is None
    assert workspace.load("lab", tmp_path).context().enabled == frozenset({"code.python"})
    plain = api.update_workspace_settings("lab", {"purpose": "general"})
    assert (plain["purpose"], plain["isolation"], plain["sandbox"]) == ("general", "folder", None)


def test_every_template_that_is_ready_makes_a_workspace(app):
    from citrusdesk.graph.validate import load_json, validate

    api = app[0]
    found = {t["id"]: t for t in api.templates()}
    assert list(found) == ["tangerine", "lime", "grapefruit", "lemon"]
    for t in found.values():
        if t["ready"]:
            made = api.create_workspace(t["id"], t["settings"], t["starter"])
            assert made["purpose"] == t["settings"]["purpose"]
            if t["starter"] != "empty":
                validate(load_json(json.dumps(api.get_graph(t["id"]))), runnable=True)
    assert found["tangerine"]["settings"]["isolation"] == "container"  # the sandbox template starts with the sandbox on


def test_example_agent_matches_the_starter():
    from citrusdesk.templates import file_agent_graph

    example = Path(__file__).parents[1] / "examples" / "read_file_agent.citrusdesk.json"
    assert example.read_text(encoding="utf-8") == dump_json(load(file_agent_graph()))


def test_example_experiment_matches_the_starter():
    from pathlib import Path

    from citrusdesk.roe.experiment import experiment_graph

    example = Path(__file__).parents[1] / "examples" / "roe_experiment.citrusdesk.json"
    assert example.read_text(encoding="utf-8") == dump_json(load(experiment_graph()))


def test_run_pauses_for_approval_then_writes(app):
    api, pushes, ws = app
    run = api.start_run("box", "line")
    waiting = pushes.wait("waiting")
    [pause] = waiting["interrupts"]
    assert pause["value"]["type"] == "approval"
    assert not (Path(ws.folder) / "log.txt").exists()
    api.resume_run(run, {pause["id"]: {"decision": "approved"}})
    assert pushes.wait("finished")["status"] == "done"
    assert "line" in (Path(ws.folder) / "log.txt").read_text(encoding="utf-8")
    # the canvas lights up each box from these: a start and an end per container
    tasks = [(m["event"]["node"], m["event"]["phase"]) for m in pushes.items
             if m["kind"] == "event" and m["event"]["mode"] == "tasks" and not m["event"]["path"]]
    assert ("write", "start") in tasks and ("write", "end") in tasks
    assert tasks.index(("write", "start")) < tasks.index(("write", "end"))


def test_prompt_is_answered_from_the_dialog(app):
    api, pushes, _ = app
    box = {}
    req = Request(tool="python", risk_class="exec", summary="run code", command="eval(x)")
    t = threading.Thread(target=lambda: box.setdefault("a", api._ask(req)))
    t.start()
    msg = pushes.wait("prompt")
    assert msg["request"]["one_time"] is True
    api.answer_prompt(msg["id"], "rejected")
    t.join(5)
    assert box["a"].decision == "rejected"
    with pytest.raises(ValueError):
        api.answer_prompt(msg["id"], "approved")  # each question is answered once

def test_stop_approval_then_restart(app):
    api, pushes, ws = app
    for _ in range(2):
        run = api.start_run("box", "line")
        pushes.wait("waiting")
        api.stop_run(run)
        assert pushes.wait("finished")["status"] == "stopped"
        reopened = Api(api._home)
        assert reopened.history("box")[0]["id"] == run
        assert reopened.history("box", run)[-1]["status"] == "stopped"
        with pytest.raises(ValueError):
            api.resume_run(run, {})
        assert not (Path(ws.folder) / "log.txt").exists()


def test_measurements_stay_in_the_selected_run(app):
    import sqlite3

    api, _, ws = app
    path = Path(ws.folder) / "roe_metrics.sqlite"
    assert api.metrics("box", "a") == []
    assert not path.exists()
    db = sqlite3.connect(path)
    try:
        db.execute("create table metrics(run_id, time, key, value)")
        db.executemany("insert into metrics values (?,?,?,?)", [
            ("a", 1, "hidden_pass_rate", "0.5"), ("a", 1, "reward", "1"),
            ("b", 2, "hidden_pass_rate", "1"), ("a", 3, "hidden_pass_rate", "0"),
        ])
        db.commit()
    finally:
        db.close()
    assert api.metrics("box", "a") == [{"hidden_pass_rate": .5, "reward": 1}, {"hidden_pass_rate": 0}]


def test_cancel_an_active_worker(app, monkeypatch):
    import asyncio
    from citrusdesk.runtime import run as runtime

    started, cleaned = threading.Event(), threading.Event()

    async def slow(*args, **kwargs):
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            cleaned.set()

    monkeypatch.setattr(runtime, "run_graph", slow)
    api, pushes, _ = app
    run = api.start_run("box", "line")
    assert started.wait(5)
    api.stop_run(run)
    assert pushes.wait("finished")["status"] == "stopped"
    assert cleaned.is_set()


def test_stop_during_preflight_prompt(app, monkeypatch):
    from citrusdesk.runtime import run as runtime

    async def ask(doc, ctx, **kwargs):
        import asyncio
        ctx.prompter(Request(tool="python", risk_class="exec", summary="sample", command="sample"))
        await asyncio.sleep(1)

    api, pushes, _ = app
    monkeypatch.setattr(runtime, "run_graph", ask)
    run = api.start_run("box", "line")
    prompt = pushes.wait("prompt")
    api.stop_run(run)
    assert pushes.wait("finished")["status"] == "stopped"
    with pytest.raises(ValueError):
        api.answer_prompt(prompt["id"], "approved")


def test_sandbox_switch(app, tmp_path, monkeypatch):
    monkeypatch.setattr("citrusdesk.isolation.docker_ready", lambda: None)
    api = app[0]
    api.update_workspace_settings("box", {"purpose": "research", "time_budget": 60})
    on = api.set_sandbox("box", True)
    assert (on["isolation"], on["sandbox"], on["purpose"], on["time_budget"]) == ("container", "ready", "research", 60)
    assert workspace.load("box", tmp_path).context().isolation == "container"
    assert api.set_sandbox("box", False)["isolation"] == "folder"


def test_safety_experiment_needs_the_passkey(app, tmp_path, monkeypatch):
    import keyring

    from citrusdesk import credentials
    from citrusdesk.risk.audit import AuditError, AuditLog, read

    saved = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, name: saved.get((service, name)))
    monkeypatch.setattr(keyring, "set_password", lambda service, name, text: saved.update({(service, name): text}))
    monkeypatch.setattr("citrusdesk.isolation.docker_ready", lambda: None)
    monkeypatch.setattr("citrusdesk.app.app.time.sleep", lambda s: None)
    api = app[0]
    lab = {"purpose": "roe-eval", "isolation": "container"}
    api.create_workspace("lab", lab)
    with pytest.raises(ValueError, match="Wrong passkey"):  # none set yet
        api.set_sandbox("lab", False)
    with pytest.raises(ValueError, match="at least"):
        api.create_passkey("abc")
    api.create_passkey("test-passkey")
    with pytest.raises(ValueError, match="already"):
        api.create_passkey("another-one")
    assert "test-passkey" not in str(saved)
    with pytest.raises(credentials.MissingCredential):  # a graph can't name it
        credentials.get("sandbox-off")
    with pytest.raises(ValueError, match="Wrong passkey"):
        api.set_sandbox("lab", False, "not-it-at-all")
    with pytest.raises(ValueError):  # Settings is not a way around it
        api.update_workspace_settings("lab", {"purpose": "roe-eval", "isolation": "folder"})
    with monkeypatch.context() as m:  # no log, no change
        m.setattr(AuditLog, "record", lambda *a, **k: (_ for _ in ()).throw(AuditError("full")))
        with pytest.raises(AuditError):
            api.set_sandbox("lab", False, "test-passkey")
    assert workspace.load("lab", tmp_path).isolation == "container"

    assert api.set_sandbox("lab", False, "test-passkey")["isolation"] == "folder"
    ctx = workspace.load("lab", tmp_path).context()
    assert (ctx.isolation, ctx.sandbox_unlocked) == ("folder", True)
    log = read(workspace.load("lab", tmp_path).audit_log)
    assert [e["result"] for e in log] == ["rejected", "rejected", "approved"] and "test-passkey" not in str(log)
    api.set_sandbox("lab", True)  # back on: the next time needs the passkey again
    assert workspace.load("lab", tmp_path).sandbox_unlocked is False
    api.set_sandbox("lab", False, "test-passkey")
    api.update_workspace_settings("lab", {"purpose": "general"})  # leaving and coming back locks it again
    with pytest.raises(ValueError):
        api.update_workspace_settings("lab", {"purpose": "roe-eval", "isolation": "folder"})

def test_the_build_ships_the_sandbox_test_runner():
    spec = Path(__file__).parents[1] / "packaging" / "citrusdesk.spec"
    assert "runtests.py" in spec.read_text(encoding="utf-8")