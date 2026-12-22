"""Validator rules."""

import copy
import json
from pathlib import Path

import pytest

from citrusdesk.graph import registry as reg
from citrusdesk.graph.drift import check_drift
from citrusdesk.graph.errors import GraphError
from citrusdesk.graph.schema import graph_hash
from citrusdesk.graph.validate import load, load_json

FIXTURE = Path(__file__).parent / "fixtures" / "triage.citrusdesk.json"


@pytest.fixture
def data():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def messages(data, runnable=False) -> str:
    with pytest.raises(GraphError) as e:
        load(data, runnable=runnable)
    return str(e.value)


def test_fixture_is_runnable(data):
    load(data, runnable=True)


@pytest.mark.parametrize("cid", ["agent-1", "1agent", "a__b", "class", "Ünï", ""])
def test_bad_container_ids(data, cid):
    data["containers"][0]["id"] = cid
    assert "container" in messages(data).lower()


def test_reserved_and_duplicate_ids(data):
    d = copy.deepcopy(data)
    d["containers"][0]["id"] = "__start__"
    assert "reserved" in messages(d)
    d = copy.deepcopy(data)
    d["containers"].append(dict(d["containers"][0]))
    assert "duplicate container" in messages(d)


def test_unknown_type_and_bad_config(data):
    d = copy.deepcopy(data)
    d["containers"][0]["type"] = "model.nope"
    assert "unknown container type" in messages(d)
    d = copy.deepcopy(data)
    d["containers"][0]["config"] = {"temprature": 0.2}
    assert "temprature" in messages(d)


def test_newer_version_is_refused(data):
    data["containers"][0]["v"] = 99
    assert "newer" in messages(data)


def test_edge_to_missing_port_and_wrong_kind(data):
    d = copy.deepcopy(data)
    d["edges"].append({"kind": "data", "from": ["inp", "message"], "to": ["agent1", "nope"]})
    assert "no input port 'nope'" in messages(d)
    d = copy.deepcopy(data)
    d["edges"].append({"kind": "flow", "from": ["inp", "message"], "to": ["view", "in"]})
    assert "joins a data port" in messages(d)


def test_data_types_must_match(data):
    data["containers"].append({"id": "emb", "type": "model.embedding", "v": 1, "config": {}})
    data["edges"].append({"kind": "data", "from": ["emb", "vector"], "to": ["agent1", "input"]})
    assert "can't connect" in messages(data)


def test_model_slot_limits(data):
    d = copy.deepcopy(data)
    d["containers"].append({"id": "llm2", "type": "model.chat", "v": 1, "config": {}})
    d["edges"].append({"kind": "slot", "from": ["llm2", "model"], "to": ["agent1", "model"]})
    assert "at most 1" in messages(d)
    d = copy.deepcopy(data)
    d["edges"] = [e for e in d["edges"] if e["from"][0] != "llm1"]
    load(d)  # a half-built graph can still be saved
    assert "needs 1" in messages(d, runnable=True)


def test_slot_names_must_match(data):
    data["edges"].append({"kind": "slot", "from": ["fs", "tools"], "to": ["agent1", "memory"]})
    assert "can't fill" in messages(data)


def test_approval_only_on_tools_edges(data):
    data["edges"][0]["approval"] = "always"  # llm1 -> agent1 model
    assert "only slot edges into a 'tools' slot" in messages(data)


def test_send_tools_are_fixed_at_always(data, monkeypatch):
    monkeypatch.setattr(reg.FileRead, "risk_class", "send")
    assert "fixed at approval 'always'" in messages(data)
    data["edges"][1]["approval"] = "always"
    load(data)


def test_code_references_must_exist(data):
    data["code"] = {}
    assert "code function 'pick'" in messages(data)


@pytest.mark.parametrize("source, why", [
    ("def other(value):\n    return 1", "named"),
    ("x = 1", "exactly one"),
    ("def pick(:\n", "syntax"),
    ("@dec\ndef pick(v):\n    return v", "decorators"),
    ("  def pick(v):\n      return v", "unexpected indent"),
])
def test_bad_code_text(data, source, why):
    data["code"]["pick"] = source
    assert why in messages(data)


def test_cycle_without_loop_is_not_runnable(data):
    # agent1 -> inp -> agent1 passes no Loop or Router.
    data["edges"].append({"kind": "flow", "from": ["agent1", "out"], "to": ["inp", "in"]})
    load(data)
    assert "would never end" in messages(data, runnable=True)


def test_cycle_through_loop_with_exit(data):
    data["containers"].append({"id": "lp", "type": "flow.loop", "v": 1, "config": {"max_iterations": 3}})
    data["edges"] = [e for e in data["edges"] if e["to"] != ["route", "in"]]
    data["edges"] += [
        {"kind": "flow", "from": ["agent1", "out"], "to": ["lp", "in"]},
        {"kind": "flow", "from": ["lp", "body"], "to": ["route", "in"]},
        {"kind": "flow", "from": ["route", "default"], "to": ["lp", "in"]},
    ]
    # Remove every way out of the lp <-> route cycle.
    data["edges"] = [e for e in data["edges"] if e["to"] != ["view", "in"] and e["from"] != ["route", "b_spam"]]
    assert "no exit" in messages(data, runnable=True)
    data["edges"].append({"kind": "flow", "from": ["lp", "done"], "to": ["view", "in"]})
    load(data, runnable=True)


def test_runnable_needs_a_start(data):
    data["edges"] = [e for e in data["edges"] if e["from"][0] != "__start__"]
    assert "nowhere to start" in messages(data, runnable=True)


def test_layout_names_known_containers(data):
    data["ui"]["pos"]["ghost"] = [1, 2]
    assert "ghost" in messages(data)


def test_unknown_schema():
    with pytest.raises(GraphError, match="unknown graph schema"):
        load({"schema": "citrusdesk.graph/v9", "graph": {"id": "x", "recursion_limit": 1}})


def test_bad_json_reports_line():
    with pytest.raises(GraphError) as e:
        load_json('{\n  "schema": \n}')
    assert e.value.issues[0].line == 3


def test_ports_are_unique_for_every_type():
    for t in reg.ALL_TYPES:
        names = [p.name for p in t().ports()]
        assert len(names) == len(set(names)), t.__name__


def test_every_type_has_a_risk_class():
    for t in reg.ALL_TYPES:
        assert t.risk_class in reg.RISK_LEVEL, t.__name__


def test_prompt_template_ports_follow_config():
    names = [p.name for p in reg.PromptTemplate(template="Hi {name}, about {topic}; bye {name}").ports()]
    assert names == ["in", "out", "name", "topic", "prompt"]


def test_drift(data):
    doc = load(data)
    h = graph_hash(doc)
    assert not check_drift(h, doc).drifted
    data["ui"]["pos"]["agent1"] = [0, 0]
    assert check_drift(h, load(data)).drifted
    assert check_drift(None, doc).drifted
    assert not check_drift(h, None).drifted
