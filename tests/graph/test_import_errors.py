"""Hand-edited Python files: what imports cleanly, and what fails with a line number."""

from pathlib import Path

import pytest

from citrusdesk.dsl.codegen import to_python
from citrusdesk.dsl.importer import from_python
from citrusdesk.graph.errors import GraphError
from citrusdesk.graph.schema import dump_json
from citrusdesk.graph.validate import load_json

FIXTURE = Path(__file__).parent / "fixtures" / "triage.citrusdesk.json"


@pytest.fixture
def canonical():
    doc = load_json(FIXTURE.read_text(encoding="utf-8"))
    return doc, to_python(doc)


HAND_EDITED = '''from citrusdesk.dsl import Graph, Agent, ChatLLM, ChatInput, FileRead, OutputViewer, Router
g = Graph(recursion_limit=50, id='triage')

@g.code
def pick(value):
    # spam check
    return 'b_spam' if 'win' in value else 'default'  # end

g.slot('llm1', 'agent1', 'model')
g.container('llm1',ChatLLM( temperature = 0.2 ))
g.container("view", OutputViewer(), v=1)
g.container('agent1', Agent(system_prompt='Sort "mail"\\nplease ✓'))
g.container("route", Router(
    branches=[{'label': 'Spam', 'id': 'b_spam'}],
    code="pick",
), v=1)
g.container('inp', ChatInput())
g.container('fs', FileRead(path=''))
g.flow('__start__', 'inp')
g.flow(src='inp', dst='agent1')
g.data('inp', 'message', 'agent1', 'input')
g.flow('agent1', 'route')
g.data('agent1', 'output', 'route', 'value')
g.flow('route', '__end__', 'b_spam')
g.flow('route', 'view', from_port='default', to_port='in')
g.data('agent1', 'output', 'view', 'value')
g.slot('fs', 'agent1', 'tools', approval='by_risk')
LAYOUT = {'pos': {'agent1': [320, 80]}, 'viewport': [0, 0, 1], 'collapsed': []}
'''


def test_hand_edited_file_imports_to_the_same_json(canonical):
    doc, py = canonical
    result = from_python(HAND_EDITED)
    assert dump_json(result.doc) == dump_json(doc)
    assert result.generated_from is None
    # The next export writes the canonical form (apart from the hash line it adds).
    assert to_python(result.doc) == py


def test_windows_line_endings_are_fine(canonical):
    doc, py = canonical
    assert dump_json(from_python(py.replace("\n", "\r\n")).doc) == dump_json(doc)


def _error_lines(text: str) -> list[int | None]:
    with pytest.raises(GraphError) as e:
        from_python(text)
    return [i.line for i in e.value.issues]


def _insert(py: str, after_line: int, new: str) -> str:
    lines = py.split("\n")
    lines.insert(after_line, new)
    return "\n".join(lines)


@pytest.mark.parametrize("bad, why", [
    ("# a note", "comment"),
    ("import os", "import"),
    ("x = 1", "assignment"),
    ("print('hi')", "call"),
    ("g.container('x', Agent(system_prompt=open('f').read()), v=1)", "non-literal"),
    ("g.container('x', Agent(**{'max_steps': 3}), v=1)", "**kwargs"),
    ("g.container('x', Spaceship(), v=1)", "unknown type"),
    ("g.flow('inp', f'{1}')", "f-string"),
    ("g.flow(*['a', 'b'])", "*args"),
    ("g.teleport('a')", "unknown method"),
    ("if True:\n    pass", "if"),
    ("g.container('x', Agent(max_steps=(1, 2)), v=1)", "tuple"),
    ("g.container('x', Agent(max_steps=float('nan')), v=1)", "nan"),
])
def test_bad_statement_fails_with_its_line(canonical, bad, why):
    _, py = canonical
    lines = _error_lines(_insert(py, 5, bad))
    assert 6 in lines, (why, lines)


def test_comment_after_code_function_is_an_error(canonical):
    _, py = canonical
    lines = py.split("\n")
    end = next(i for i, ln in enumerate(lines) if ln.endswith("# end"))
    lines.insert(end + 1, "    # trailing note, outside the function body")
    assert _error_lines("\n".join(lines)) == [end + 2]


def test_comments_inside_code_function_are_kept(canonical):
    doc, py = canonical
    assert "# spam check" in from_python(py).doc.code["pick"]
    assert from_python(py).doc.code["pick"].endswith("# end")


def test_validation_errors_point_at_the_line(canonical):
    _, py = canonical
    bad = py.replace('g.flow("agent1", "route")', 'g.flow("agent1", "nowhere")')
    line = py.split("\n").index('g.flow("agent1", "route")') + 1
    assert line in _error_lines(bad)


def test_wrong_config_type_points_at_the_line(canonical):
    _, py = canonical
    bad = py.replace("ChatLLM(temperature=0.2)", 'ChatLLM(temperature="hot")')
    line = next(i for i, ln in enumerate(py.split("\n"), 1) if "ChatLLM(" in ln)
    assert line in _error_lines(bad)


def test_graph_must_be_created_before_use():
    assert _error_lines("from citrusdesk.dsl import *\ng.flow('a', 'b')\ng = Graph('x', recursion_limit=5)") == [2]


def test_missing_graph():
    with pytest.raises(GraphError, match="never creates the graph"):
        from_python("from citrusdesk.dsl import *\n")


def test_docstring_is_an_error():
    assert _error_lines('"""My graph."""\nfrom citrusdesk.dsl import *\ng = Graph("x", recursion_limit=5)') == [1]


def test_decorator_other_than_g_code_is_an_error():
    text = "from citrusdesk.dsl import *\ng = Graph('x', recursion_limit=5)\n@staticmethod\ndef f():\n    pass\n"
    assert _error_lines(text) == [4]


def test_importer_never_runs_code(tmp_path):
    marker = tmp_path / "ran.txt"
    text = (
        "from citrusdesk.dsl import *\n"
        "g = Graph('x', recursion_limit=5)\n"
        "@g.code\n"
        "def f(value):\n"
        f"    open({str(marker)!r}, 'w').write('ran')\n"
        "    return value\n"
        f"g.container('p', Python(code='f'), v=1)\n"
    )
    result = from_python(text)
    assert "open(" in result.doc.code["f"]
    assert not marker.exists()
