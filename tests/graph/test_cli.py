import shutil
from pathlib import Path

from citrusdesk.cli import main, schema_text

FIXTURE = Path(__file__).parent / "fixtures" / "triage.citrusdesk.json"
SCHEMA_FILE = Path(__file__).parents[2] / "schemas" / "citrusdesk.graph.v1.json"


def test_validate(capsys):
    assert main(["validate", str(FIXTURE), "--runnable"]) == 0
    assert "ok (runnable)" in capsys.readouterr().out


def test_export_import_round_trip(tmp_path):
    graph = tmp_path / "triage.citrusdesk.json"
    shutil.copy(FIXTURE, graph)
    py = tmp_path / "triage.py"
    assert main(["export", str(graph), "--as", "py", "-o", str(py)]) == 0
    assert main(["export", str(graph), "--as", "json", "-o", str(graph)]) == 0  # canonical form
    before = graph.read_text(encoding="utf-8")
    assert main(["import", str(py), "-o", str(graph)]) == 0
    assert graph.read_text(encoding="utf-8") == before


def test_import_warns_on_drift(tmp_path, capsys):
    graph = tmp_path / "triage.citrusdesk.json"
    shutil.copy(FIXTURE, graph)
    py = tmp_path / "triage.py"
    main(["export", str(graph), "--as", "py", "-o", str(py)])
    # Someone moves a box on the canvas after the export.
    graph.write_text(graph.read_text(encoding="utf-8").replace("[320,80]", "[10,10]"), encoding="utf-8")
    changed = graph.read_text(encoding="utf-8")
    assert main(["import", str(py), "-o", str(graph)]) == 3
    assert "graph changed since this file was exported" in capsys.readouterr().err
    assert graph.read_text(encoding="utf-8") == changed
    assert main(["import", str(py), "-o", str(graph), "--force"]) == 0


def test_errors_are_reported_with_lines(tmp_path, capsys):
    bad = tmp_path / "bad.py"
    bad.write_text("from citrusdesk.dsl import *\n# note\ng = Graph('x', recursion_limit=5)\n", encoding="utf-8")
    assert main(["import", str(bad)]) == 2
    assert "line 2:" in capsys.readouterr().err


def test_schema_file_is_up_to_date():
    assert SCHEMA_FILE.read_text(encoding="utf-8") == schema_text(), "run: citrusdesk schema -o schemas/citrusdesk.graph.v1.json"
