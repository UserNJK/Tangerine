"""Phase 4 acceptance through the CLI: workspaces, approval, export → hand edit → import → run."""

from __future__ import annotations

import pytest

from citrusdesk import workspace
from citrusdesk.cli import main
from citrusdesk.dsl import HTTPRequest
from citrusdesk.graph.schema import dump_json
from citrusdesk.graph.validate import load
from tests.runtime.test_traps import approval_graph


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["new", "box"]) == 0
    ws = workspace.load("box")
    ws.graph_path.write_text(dump_json(load(approval_graph().doc)), encoding="utf-8")
    return ws


def test_new_refuses_bad_names_and_duplicates(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["new", "../evil"]) == 2
    assert main(["new", "box"]) == 0
    assert main(["new", "box"]) == 2
    assert "already exists" in capsys.readouterr().err


def test_approve_write_export_edit_import_run_again(box, monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    log = tmp_path / "box" / "log.txt"

    assert main(["run", "box", "--input", "line"]) == 0
    first = log.read_text(encoding="utf-8")
    assert "line" in first

    assert main(["export", "box", "--as", "py", "-o", "g.py"]) == 0
    py = (tmp_path / "g.py").read_text(encoding="utf-8")
    edited = py.replace('"Write it?"', "'Write it?'").replace(", ", ",  ")  # quotes and spacing, same meaning
    assert edited != py
    (tmp_path / "g.py").write_text(edited, encoding="utf-8")
    assert main(["import", "g.py", "--workspace", "box"]) == 0

    assert main(["run", "box", "--input", "line"]) == 0
    assert log.read_text(encoding="utf-8") == first * 2  # same result again
    assert (box.dir / "audit.jsonl").exists()


def test_rejected_approval_writes_nothing(box, monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert main(["run", "box", "--input", "line"]) == 0
    assert not (tmp_path / "box" / "log.txt").exists()


def test_import_lists_missing_credentials(box, vault, tmp_path, capsys):
    g = approval_graph()
    g.container("call", HTTPRequest(url="https://example.com", auth="bearer", credential="gh_token"))
    (tmp_path / "g.json").write_text(dump_json(load(g.doc)), encoding="utf-8")
    assert main(["export", "g.json", "--as", "py", "-o", "g.py"]) == 0
    assert main(["import", "g.py", "--workspace", "box", "--force"]) == 0
    assert "missing credential: 'gh_token'" in capsys.readouterr().err
