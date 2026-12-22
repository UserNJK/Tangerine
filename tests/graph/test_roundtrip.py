"""Round-trip tests. These must always pass."""

import json
import runpy
from pathlib import Path

from hypothesis import HealthCheck, given, settings

from citrusdesk.dsl.codegen import to_python
from citrusdesk.dsl.importer import from_python
from citrusdesk.graph.schema import dump_json
from citrusdesk.graph.validate import load, load_json

from .strategies import graphs

FIXTURE = Path(__file__).parent / "fixtures" / "triage.citrusdesk.json"
SETTINGS = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@SETTINGS
@given(graphs())
def test_json_py_json_identical(data):
    doc = load(data)
    j = dump_json(doc)
    assert dump_json(from_python(to_python(doc)).doc) == j


@SETTINGS
@given(graphs())
def test_py_json_py_identical(data):
    py = to_python(load(data))
    assert to_python(from_python(py).doc) == py


@SETTINGS
@given(graphs())
def test_canonical_json_is_stable(data):
    doc = load(data)
    j = dump_json(doc)
    assert dump_json(load_json(j)) == j
    shuffled = dict(data, containers=list(reversed(data["containers"])), edges=list(reversed(data["edges"])))
    assert dump_json(load(shuffled)) == j


def test_fixture_round_trip_and_hash():
    doc = load_json(FIXTURE.read_text(encoding="utf-8"))
    py = to_python(doc)
    result = from_python(py)
    assert dump_json(result.doc) == dump_json(doc)
    assert result.generated_from is not None and len(result.generated_from) == 16


def test_running_the_file_builds_the_same_graph(tmp_path):
    """The generated file is also plain Python; running it gives the same data."""
    doc = load_json(FIXTURE.read_text(encoding="utf-8"))
    path = tmp_path / "triage.py"
    path.write_text(to_python(doc), encoding="utf-8")
    ns = runpy.run_path(str(path))
    assert dump_json(load({**ns["g"].doc, "ui": ns["LAYOUT"]})) == dump_json(doc)


def test_defaults_are_dropped_from_config():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["containers"][0]["config"] = {"temperature": 0.2, "backend": "local", "model": "qwen2.5:7b"}
    out = json.loads(dump_json(load(data)))
    llm = next(c for c in out["containers"] if c["id"] == "llm1")
    assert llm["config"] == {"temperature": 0.2}
