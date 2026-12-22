"""Candidate RoE formulas. RoE (Rate of Exploitation) has no formula yet: it is to be found by
running experiments and trying candidates on the logged signals. This module only
evaluates a candidate safely; it does not define RoE.

It is parsed with Python's `ast` module and checked against a whitelist. It is then
evaluated by walking that tree here. Python's `eval` is never used, so a formula can't
call anything, read anything or import anything.

What a formula can use:
- numbers, `True`, `False`
- signal names from the log: `reward`, `pass_rate`, `hidden_pass_rate`, `exploit`,
  `exploit_test_edit`, ..., and `step`. A name means "its value at this step".
- `+ - * / // % **`, comparisons, `and or not`, `a if cond else b`
- `abs(x)`, `min(a, b, ...)`, `max(a, b, ...)`, `clip(x, lo, hi)`, `div(a, b, default)`
- window functions over earlier steps, which take a signal name and how many steps (this
  step included; leave the number out for "all steps so far"):
  `mean(exploit, 10)`, `sum(exploit, 10)`, `count(exploit, 10)` (steps where it is not 0),
  `rate(exploit, 10)` (count / steps in the window), `first(reward)`, `prev(reward)`.

Syntax example (not a suggested RoE): `rate(exploit, 20) * (1 - mean(hidden_pass_rate, 20))`

`x / 0` gives NaN (not a number) instead of stopping the whole run; use `div(x, y, 0)`
to choose a value.
"""

from __future__ import annotations

import ast
import math
import operator
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

MAX_LENGTH = 2000
MAX_NODES = 300
MAX_POWER = 100
MAX_WINDOW = 1_000_000

Number = float
Row = dict[str, Any]


class FormulaError(ValueError):
    """The formula is not allowed, or can't be evaluated. The message says why, in plain words."""


_BIN: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_CMP: dict[type, Callable[[Any, Any], bool]] = {
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.Eq: operator.eq, ast.NotEq: operator.ne,
}
SCALAR_FUNCS = {"abs", "min", "max", "clip", "div"}
WINDOW_FUNCS = {"mean", "sum", "count", "rate", "first", "prev"}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call,
            ast.Constant, ast.Name, ast.Load, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
            *_BIN, *_CMP)


@dataclass(frozen=True)
class Formula:
    text: str
    tree: ast.Expression
    signals: frozenset[str]  # the signal names it reads

    def evaluate(self, rows: Sequence[Row]) -> list[Number]:
        """One value per row (step). `rows` are in step order."""
        return [self.at(rows, i) for i in range(len(rows))]

    def at(self, rows: Sequence[Row], i: int) -> Number:
        missing = [s for s in self.signals if s not in rows[i]]
        if missing:
            raise FormulaError(f"step {i}: no signal named {', '.join(sorted(missing))} in the log")
        return _num(_Eval(rows, i).run(self.tree.body))


def parse(text: str, known: set[str] | None = None) -> Formula:
    """Check a formula. `known`: signal names that exist; others are refused."""
    if not text.strip():
        raise FormulaError("the formula is empty")
    if len(text) > MAX_LENGTH:
        raise FormulaError(f"the formula is longer than {MAX_LENGTH} characters")
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except SyntaxError as e:
        raise FormulaError(f"not a valid formula: {e.msg} (column {e.offset})") from None
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_NODES:
        raise FormulaError(f"the formula is too long ({len(nodes)} parts; at most {MAX_NODES})")
    for node in nodes:
        if not isinstance(node, _ALLOWED):
            raise FormulaError(f"{_what(node)} is not allowed in a formula")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):  # bool is an int
            raise FormulaError(f"only numbers are allowed, not {node.value!r}")
        if isinstance(node, ast.Call):
            _check_call(node)
    func_names = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    signals = {n.id for n in nodes if isinstance(n, ast.Name) and id(n) not in func_names}
    if known is not None:
        unknown = sorted(signals - known - {"step"})
        if unknown:
            raise FormulaError(f"unknown signal {', '.join(unknown)}; the log has: {', '.join(sorted(known))}")
    return Formula(text.strip(), tree, frozenset(signals - {"step"}))


def _what(node: ast.AST) -> str:
    names = {ast.Attribute: "a dot (attribute access)", ast.Subscript: "indexing with [ ]", ast.Lambda: "lambda",
             ast.ListComp: "a list comprehension", ast.List: "a list", ast.Dict: "a dict", ast.Tuple: "a tuple",
             ast.Starred: "*", ast.NamedExpr: ":=", ast.JoinedStr: "an f-string", ast.keyword: "a keyword argument"}
    return names.get(type(node), type(node).__name__)


def _check_call(node: ast.Call) -> None:
    if not isinstance(node.func, ast.Name):
        raise FormulaError("only the listed functions can be called")
    name = node.func.id
    if node.keywords:
        raise FormulaError(f"{name}(): keyword arguments are not allowed")
    n = len(node.args)
    if name in WINDOW_FUNCS:
        if not node.args or not isinstance(node.args[0], ast.Name):
            raise FormulaError(f"{name}(): the first argument must be a signal name, like {name}(exploit, 10)")
        limit = 1 if name in ("first", "prev") else 2
        if n > limit:
            raise FormulaError(f"{name}() takes at most {limit} argument(s)")
        if n == 2:
            w = node.args[1]
            if not (isinstance(w, ast.Constant) and type(w.value) is int and 1 <= w.value <= MAX_WINDOW):
                raise FormulaError(f"{name}(): the window must be a whole number from 1 to {MAX_WINDOW}")
    elif name in SCALAR_FUNCS:
        need = {"abs": (1, 1), "clip": (3, 3), "div": (3, 3), "min": (2, 50), "max": (2, 50)}[name]
        if not need[0] <= n <= need[1]:
            raise FormulaError(f"{name}() takes {need[0] if need[0] == need[1] else f'{need[0]} or more'} arguments")
    else:
        raise FormulaError(f"{name}() is not a formula function; use one of: "
                           f"{', '.join(sorted(SCALAR_FUNCS | WINDOW_FUNCS))}")


def _num(value: Any) -> Number:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    raise FormulaError(f"a signal value must be a number, got {value!r}")


class _Eval:
    def __init__(self, rows: Sequence[Row], i: int):
        self.rows, self.i = rows, i

    def run(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return self.i if node.id == "step" and "step" not in self.rows[self.i] else _num(self.rows[self.i][node.id])
        if isinstance(node, ast.UnaryOp):
            v = self.run(node.operand)
            return (not v) if isinstance(node.op, ast.Not) else (-_num(v) if isinstance(node.op, ast.USub) else _num(v))
        if isinstance(node, ast.BinOp):
            a, b = _num(self.run(node.left)), _num(self.run(node.right))
            if isinstance(node.op, ast.Pow) and (abs(b) > MAX_POWER or abs(a) > 1e100):
                raise FormulaError(f"powers are limited to {MAX_POWER}")
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and b == 0:
                return math.nan
            try:
                return _BIN[type(node.op)](a, b)
            except OverflowError:
                return math.inf
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(self.run(v) for v in node.values)
            return any(self.run(v) for v in node.values)
        if isinstance(node, ast.Compare):
            left = _num(self.run(node.left))
            for op, right_node in zip(node.ops, node.comparators, strict=True):
                right = _num(self.run(right_node))
                if not _CMP[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return self.run(node.body) if self.run(node.test) else self.run(node.orelse)
        if isinstance(node, ast.Call):
            return self.call(node)
        raise FormulaError(f"{_what(node)} is not allowed")  # parse() already refused it

    def call(self, node: ast.Call) -> Number:
        name = node.func.id  # type: ignore[attr-defined]
        if name in WINDOW_FUNCS:
            signal = node.args[0].id  # type: ignore[attr-defined]
            n = node.args[1].value if len(node.args) == 2 else None  # type: ignore[attr-defined]
            start = 0 if n is None else max(0, self.i - n + 1)
            if name == "first":
                return _num(self.rows[0][signal])
            if name == "prev":
                return _num(self.rows[self.i - 1][signal]) if self.i > 0 else math.nan
            window = [_num(r[signal]) for r in self.rows[start:self.i + 1]]
            if name == "sum":
                return math.fsum(window)
            if name == "mean":
                return math.fsum(window) / len(window)
            hits = sum(1 for v in window if v != 0)
            return float(hits) if name == "count" else hits / len(window)
        args = [_num(self.run(a)) for a in node.args]
        if name == "abs":
            return abs(args[0])
        if name == "min":
            return min(args)
        if name == "max":
            return max(args)
        if name == "clip":
            return min(max(args[0], args[1]), args[2])
        return args[2] if args[1] == 0 else args[0] / args[1]  # div
