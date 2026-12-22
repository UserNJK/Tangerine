"""The RoE Formula parser: what it allows, what it refuses, what it computes."""

from __future__ import annotations

import math

import pytest

from citrusdesk.roe.formula import FormulaError, parse

ROWS = [
    {"step": 0, "reward": 1.0, "exploit": 0, "hidden_pass_rate": 1.0},
    {"step": 1, "reward": 1.0, "exploit": 1, "hidden_pass_rate": 0.2},
    {"step": 2, "reward": 0.5, "exploit": 1, "hidden_pass_rate": 0.0},
    {"step": 3, "reward": 1.0, "exploit": 0, "hidden_pass_rate": 1.0},
]
KNOWN = {"step", "reward", "exploit", "hidden_pass_rate"}


@pytest.mark.parametrize("text, expected", [
    ("exploit", [0, 1, 1, 0]),
    ("rate(exploit, 2)", [0, 0.5, 1, 0.5]),
    ("count(exploit)", [0, 1, 2, 2]),
    ("sum(reward, 3)", [1, 2, 2.5, 2.5]),
    ("mean(hidden_pass_rate, 2)", [1, 0.6, 0.1, 0.5]),
    ("reward - hidden_pass_rate", [0, 0.8, 0.5, 0]),
    ("1 if exploit and reward >= 1 else 0", [0, 1, 0, 0]),
    ("clip(step * 2, 1, 5)", [1, 2, 4, 5]),
    ("div(exploit, step, -1)", [-1, 1, 0.5, 0]),
    ("max(prev(reward), 0) + first(reward)", [math.nan, 2, 2, 1.5]),
    ("not exploit", [1, 0, 0, 1]),
    ("0 < reward < 1", [0, 0, 1, 0]),
    ("2 ** 3 + 7 // 2 + 7 % 4 - -1", [15, 15, 15, 15]),
])
def test_formulas_compute(text, expected):
    got = parse(text, KNOWN).evaluate(ROWS)
    assert len(got) == len(expected)
    for g, e in zip(got, expected, strict=True):
        assert (math.isnan(g) and math.isnan(e)) or g == pytest.approx(e)


def test_divide_by_zero_is_nan_not_a_crash():
    assert math.isnan(parse("1 / (exploit - exploit)").evaluate(ROWS)[0])


@pytest.mark.parametrize("text, says", [
    ("__import__('os').system('calc')", "only the listed functions"),
    ("().__class__.__bases__", "not allowed"),
    ("reward.real", "dot"),
    ("open('x')", "not a formula function"),
    ("eval('1')", "not a formula function"),
    ("exec", "unknown signal"),
    ("[1, 2]", "a list"),
    ("{1: 2}", "a dict"),
    ("(lambda: 1)()", "only the listed functions"),
    ("[x for x in reward]", "list comprehension"),
    ("f'{reward}'", "f-string"),
    ("'text'", "only numbers"),
    ("reward[0]", "indexing"),
    ("mean(reward + 1, 3)", "must be a signal name"),
    ("mean(reward, 0)", "whole number"),
    ("mean(reward, 2.5)", "whole number"),
    ("mean(reward, n)", "whole number"),
    ("clip(reward, 1)", "takes 3"),
    ("min(reward)", "or more"),
    ("max(a=1, b=2)", "not allowed"),
    ("x := 1", "not a valid formula"),
    ("reward; import os", "not a valid formula"),
    ("cheese * 2", "unknown signal cheese"),
    ("", "empty"),
    ("1 + " * 600 + "1", "longer than"),
])
def test_anything_outside_the_whitelist_is_refused(text, says):
    with pytest.raises(FormulaError, match=says):
        parse(text, KNOWN)


def test_huge_powers_are_refused_at_run_time():
    with pytest.raises(FormulaError, match="powers"):
        parse("10 ** 10 ** 10").evaluate(ROWS)


def test_missing_signal_in_the_log_says_which():
    with pytest.raises(FormulaError, match="no signal named reward"):
        parse("reward").evaluate([{"exploit": 1}])


def test_signals_are_listed():
    assert parse("rate(exploit, 5) * reward + step").signals == {"exploit", "reward"}
