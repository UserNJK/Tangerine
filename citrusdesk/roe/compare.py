"""Compare RoE Formula versions on the same logged steps.

The logged steps come from a Metric Logger's file (SQLite or CSV). One call of the
logger is one step: its rows share run_id and time.
"""

from __future__ import annotations

import csv
import json
import math
import sqlite3
from pathlib import Path
from typing import Any

from citrusdesk.roe.formula import FormulaError, parse


def load_steps(path: Path, run_name: str) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"no metric log at {path}; run the graph with a Metric Logger first")
    if path.suffix.lower() == ".csv":
        with open(path, newline="", encoding="utf-8") as f:
            raw = [(r["run_id"], float(r["time"]), r["key"], r["value"]) for r in csv.DictReader(f) if r["run_name"] == run_name]
    else:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            raw = db.execute("select run_id, time, key, value from metrics where run_name = ? order by rowid",
                             (run_name,)).fetchall()
        finally:
            db.close()
    steps: dict[tuple[str, float], dict[str, Any]] = {}
    for run_id, time, k, value in raw:
        steps.setdefault((run_id, time), {})[k] = json.loads(value)
    return [steps[s] for s in sorted(steps, key=lambda s: s[1])]


def compare(steps: list[dict[str, Any]], versions: list[tuple[str, str]]) -> dict[str, Any]:
    """`versions`: (version name, formula). Returns {"table": rows, "chart": series}."""
    if not versions:
        raise ValueError("add at least one formula version to compare")
    known = set().union(*(s.keys() for s in steps)) if steps else set()
    columns: dict[str, list[float | None]] = {}
    for name, text in versions:
        values = parse(text, known or None).evaluate(steps)
        columns[name] = [None if math.isnan(v) or math.isinf(v) else round(v, 6) for v in values]
    xs = [s.get("step", i) for i, s in enumerate(steps)]
    table = [{"step": x, **{n: col[i] for n, col in columns.items()}} for i, x in enumerate(xs)]
    chart = {"type": "line", "x": xs, "series": [{"name": n, "values": col} for n, col in columns.items()]}
    return {"table": table, "chart": chart}


__all__ = ["FormulaError", "compare", "load_steps"]
