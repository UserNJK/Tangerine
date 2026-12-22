"""Python graph file -> graph JSON, without running the file.

The file is parsed with `ast`; every argument is read with `ast.literal_eval`.
Anything that isn't one of the allowed statements stops the import with a line
number. Nothing is dropped silently: a comment outside a @g.code function would
be lost on the next export, so it is an error too.

Allowed at the top level of the file:
- `from citrusdesk.dsl import ...`
- `GENERATED_FROM = "<hash>"`               (written by export; used by the drift check)
- `g = Graph("<id>", recursion_limit=<n>)`  (once, before any `g.` call)
- `g.container(...)`, `g.flow(...)`, `g.data(...)`, `g.slot(...)` with literal arguments
- `@g.code` functions (any Python inside, stored exactly as written)
- `LAYOUT = {...}`                          (once)
"""

from __future__ import annotations

import ast
import inspect
import io
import tokenize
from dataclasses import dataclass
from typing import Any

from citrusdesk.dsl import Graph
from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.graph.ids import edge_id
from citrusdesk.graph.registry import BY_DSL_NAME
from citrusdesk.graph.schema import SCHEMA, GraphDoc, check_json_value
from citrusdesk.graph.validate import load

_EDGE_METHODS = {"flow", "data", "slot"}
_SIGNATURES = {name: inspect.signature(getattr(Graph, name)) for name in ("container", "flow", "data", "slot")}


@dataclass
class ImportResult:
    doc: GraphDoc
    generated_from: str | None  # hash of the graph this file was exported from, if any


class _Fail(Exception):
    def __init__(self, line: int | None, message: str):
        self.issue = Issue("file", message, line)


def from_python(text: str) -> ImportResult:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        raise GraphError([Issue("file", f"syntax error: {e.msg}", e.lineno)]) from None

    reader = _Reader(text)
    try:
        reader.read(tree)
    except _Fail as f:
        raise GraphError([f.issue]) from None
    if reader.issues:
        raise GraphError(reader.issues)

    data = reader.data()
    try:
        doc = load(data)
    except GraphError as e:
        raise GraphError([reader.locate(i) for i in e.issues]) from None
    return ImportResult(doc, reader.generated_from)


class _Reader:
    def __init__(self, text: str):
        self.lines = text.split("\n")
        self.text = text
        self.issues: list[Issue] = []
        self.gvar: str | None = None
        self.graph: dict[str, Any] | None = None
        self.graph_line: int | None = None
        self.generated_from: str | None = None
        self.layout: dict[str, Any] | None = None
        self.layout_line: int | None = None
        self.containers: list[dict[str, Any]] = []
        self.edges: list[dict[str, Any]] = []
        self.code: dict[str, str] = {}
        self.where_line: dict[str, int] = {}  # "containers.x" / "edges[...]" / "code.f" -> line

    # ------------------------------------------------------------ top level

    def read(self, tree: ast.Module) -> None:
        code_ranges: list[tuple[int, int]] = []
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.module == "citrusdesk.dsl" and stmt.level == 0:
                continue
            if isinstance(stmt, ast.Assign):
                self._assign(stmt)
            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                self._call(stmt.value)
            elif isinstance(stmt, ast.FunctionDef):
                code_ranges.append(self._function(stmt))
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                raise _Fail(stmt.lineno, "only `from citrusdesk.dsl import ...` is allowed at the top level; "
                                         "put other imports inside a @g.code function")
            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                raise _Fail(stmt.lineno, "a docstring would be lost on export; remove it or move it into a @g.code function")
            else:
                raise _Fail(stmt.lineno, f"{type(stmt).__name__} statements are not allowed here; "
                                         "free Python goes inside @g.code functions")
        self._check_comments(code_ranges)
        if self.graph is None:
            raise _Fail(None, "the file never creates the graph: add `g = Graph(\"<id>\", recursion_limit=25)`")

    def _assign(self, stmt: ast.Assign) -> None:
        if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            raise _Fail(stmt.lineno, "only simple `NAME = ...` assignments are allowed")
        name = stmt.targets[0].id
        if name == "GENERATED_FROM":
            value = self._literal(stmt.value)
            if not isinstance(value, str):
                raise _Fail(stmt.lineno, "GENERATED_FROM must be a string")
            self.generated_from = value
        elif name == "LAYOUT":
            if self.layout is not None:
                raise _Fail(stmt.lineno, "LAYOUT is set twice")
            value = self._literal(stmt.value)
            if not isinstance(value, dict):
                raise _Fail(stmt.lineno, "LAYOUT must be a dict")
            self.layout, self.layout_line = value, stmt.lineno
        elif isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == "Graph":
            if self.gvar is not None:
                raise _Fail(stmt.lineno, "the graph is created twice")
            args, kwargs = self._args(stmt.value)
            try:
                bound = inspect.signature(Graph).bind(*args, **kwargs)
            except TypeError as e:
                raise _Fail(stmt.lineno, f"Graph(...): {e}") from None
            self.gvar, self.graph, self.graph_line = name, dict(bound.arguments), stmt.lineno
        else:
            raise _Fail(stmt.lineno, f"assignment to {name!r} is not allowed; "
                                     "only GENERATED_FROM, LAYOUT and the Graph are")

    def _call(self, call: ast.Call) -> None:
        func = call.func
        if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
            raise _Fail(call.lineno, "only g.container / g.flow / g.data / g.slot calls are allowed here")
        if self.gvar is None or func.value.id != self.gvar:
            raise _Fail(call.lineno, f"{func.value.id!r} is not the graph; create it first with `g = Graph(...)`")
        method = func.attr
        if method == "container":
            self._container(call)
        elif method in _EDGE_METHODS:
            self._edge(method, call)
        else:
            raise _Fail(call.lineno, f"g.{method}(...) is not a graph method")

    def _container(self, call: ast.Call) -> None:
        if len(call.args) < 2 or not isinstance(call.args[1], ast.Call):
            raise _Fail(call.lineno, 'write containers as g.container("id", TypeName(...), v=1)')
        spec = call.args[1]
        if not isinstance(spec.func, ast.Name) or spec.func.id not in BY_DSL_NAME:
            name = ast.unparse(spec.func)
            raise _Fail(spec.lineno, f"unknown container type {name!r}; known: {', '.join(sorted(BY_DSL_NAME))}")
        cls = BY_DSL_NAME[spec.func.id]
        if spec.args:
            raise _Fail(spec.lineno, f"{cls.__name__}(...) takes keyword arguments only")
        _, config = self._args(spec)
        rest = ast.Call(func=call.func, args=[call.args[0], *call.args[2:]], keywords=call.keywords)
        ast.copy_location(rest, call)
        args, kwargs = self._args(rest)
        try:
            bound = _SIGNATURES["container"].bind(None, args[0], None, *args[1:], **kwargs)
        except TypeError as e:
            raise _Fail(call.lineno, f"g.container(...): {e}") from None
        cid, v = bound.arguments["id"], bound.arguments.get("v") or cls.version
        self.containers.append({"id": cid, "type": cls.type_id, "v": v, "config": config})
        self.where_line[f"containers.{cid}"] = call.lineno

    def _edge(self, method: str, call: ast.Call) -> None:
        args, kwargs = self._args(call)
        try:
            b = _SIGNATURES[method].bind(None, *args, **kwargs)
        except TypeError as e:
            raise _Fail(call.lineno, f"g.{method}(...): {e}") from None
        b.apply_defaults()
        a = b.arguments
        if method == "flow":
            edge = {"kind": "flow", "from": [a["src"], a["from_port"]], "to": [a["dst"], a["to_port"]]}
        elif method == "data":
            edge = {"kind": "data", "from": [a["src"], a["src_port"]], "to": [a["dst"], a["dst_port"]]}
        else:
            edge = {"kind": "slot", "from": [a["src"], a["slot"]], "to": [a["dst"], a["slot"]]}
            if a["approval"] is not None:
                edge["approval"] = a["approval"]
        self.edges.append(edge)
        try:
            self.where_line[f"edges[{edge_id(edge['kind'], *edge['from'], *edge['to'])}]"] = call.lineno
        except TypeError:
            pass  # non-string ends; validation reports them

    def _function(self, fn: ast.FunctionDef) -> tuple[int, int]:
        decorators = fn.decorator_list
        is_code = (
            len(decorators) == 1
            and isinstance(decorators[0], ast.Attribute)
            and isinstance(decorators[0].value, ast.Name)
            and decorators[0].value.id == self.gvar
            and decorators[0].attr == "code"
        )
        if not is_code:
            raise _Fail(fn.lineno, "top-level functions must have exactly one decorator: @g.code")
        if fn.name in self.code:
            raise _Fail(fn.lineno, f"code function {fn.name!r} is defined twice")
        assert fn.end_lineno is not None
        # Whole lines, so a comment at the end of the last line is kept too.
        self.code[fn.name] = "\n".join(self.lines[fn.lineno - 1 : fn.end_lineno])
        self.where_line[f"code.{fn.name}"] = fn.lineno
        return fn.lineno, fn.end_lineno

    def _check_comments(self, code_ranges: list[tuple[int, int]]) -> None:
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(self.text).readline))
        except (tokenize.TokenError, SyntaxError) as e:
            raise _Fail(None, f"can't read the file: {e}") from None
        for tok in tokens:
            if tok.type != tokenize.COMMENT:
                continue
            line = tok.start[0]
            if not any(lo <= line <= hi for lo, hi in code_ranges):
                self.issues.append(Issue(
                    "file", "a comment outside a @g.code function would be lost on export; "
                            "move it into a @g.code function or delete it", line))

    # ------------------------------------------------------------ helpers

    def _args(self, call: ast.Call) -> tuple[list[Any], dict[str, Any]]:
        args = []
        for node in call.args:
            if isinstance(node, ast.Starred):
                raise _Fail(node.lineno, "*args is not allowed; write each argument out")
            args.append(self._literal(node))
        kwargs: dict[str, Any] = {}
        for kw in call.keywords:
            if kw.arg is None:
                raise _Fail(kw.value.lineno, "**kwargs is not allowed; write each argument out")
            if kw.arg in kwargs:
                raise _Fail(kw.value.lineno, f"argument {kw.arg!r} is given twice")
            kwargs[kw.arg] = self._literal(kw.value)
        return args, kwargs

    def _literal(self, node: ast.expr) -> Any:
        try:
            value = ast.literal_eval(node)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            raise _Fail(node.lineno, f"only literal values are allowed here, not `{ast.unparse(node)}`") from None
        try:
            check_json_value(value, "value")
        except ValueError as e:
            raise _Fail(node.lineno, str(e)) from None
        return value

    def data(self) -> dict[str, Any]:
        assert self.graph is not None
        out: dict[str, Any] = {
            "schema": SCHEMA,
            "graph": self.graph,
            "containers": self.containers,
            "edges": self.edges,
            "code": self.code,
        }
        if self.layout is not None:
            out["ui"] = self.layout
        return out

    def locate(self, issue: Issue) -> Issue:
        """Add the file line number to a validation problem, when we know it."""
        where = issue.where
        line = None
        for key, ln in self.where_line.items():
            if where == key or where.startswith(key + ".") or where.startswith(key + "["):
                line = ln
                break
        if line is None and where.startswith("graph"):
            line = self.graph_line
        if line is None and where.startswith("ui"):
            line = self.layout_line
        return Issue(where, issue.message, line)
