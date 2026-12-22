"""Graph JSON -> canonical Python file.

Only literal calls are written. Values use JSON-style literals (double quotes,
sorted dict keys), so the output is the same every time for the same graph.
"""

from __future__ import annotations

import json
import math
from typing import Any

from citrusdesk.graph.registry import get_type
from citrusdesk.graph.schema import GraphDoc, canonical_data, graph_hash


def py_literal(value: Any) -> str:
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{value} can't be written to a graph file")
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(py_literal(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{py_literal(k)}: {py_literal(value[k])}" for k in sorted(value)) + "}"
    raise ValueError(f"{type(value).__name__} values can't be written to a graph file")


def to_python(doc: GraphDoc) -> str:
    """Write a validated graph as a canonical Python file."""
    data = canonical_data(doc)
    out = [
        "from citrusdesk.dsl import *",
        "",
        f"GENERATED_FROM = {py_literal(graph_hash(doc))}",
        "",
        f"g = Graph({py_literal(data['graph']['id'])}, recursion_limit={data['graph']['recursion_limit']})",
    ]

    if data["containers"]:
        out.append("")
        for c in data["containers"]:
            cls = get_type(c["type"])
            fields = list(cls.model_fields)
            args = ", ".join(
                f"{k}={py_literal(c['config'][k])}" for k in sorted(c["config"], key=fields.index)
            )
            out.append(f"g.container({py_literal(c['id'])}, {cls.__name__}({args}), v={c['v']})")

    if data["edges"]:
        out.append("")
        for e in data["edges"]:
            (src, sport), (dst, dport) = e["from"], e["to"]
            if e["kind"] == "flow":
                extra = ""
                if sport != "out":
                    extra += f", from_port={py_literal(sport)}"
                if dport != "in":
                    extra += f", to_port={py_literal(dport)}"
                out.append(f"g.flow({py_literal(src)}, {py_literal(dst)}{extra})")
            elif e["kind"] == "data":
                out.append(f"g.data({py_literal(src)}, {py_literal(sport)}, {py_literal(dst)}, {py_literal(dport)})")
            else:
                extra = f", approval={py_literal(e['approval'])}" if "approval" in e else ""
                out.append(f"g.slot({py_literal(src)}, {py_literal(dst)}, {py_literal(dport)}{extra})")

    for source in data["code"].values():
        out += ["", "", "@g.code", source]

    out += ["", "", f"LAYOUT = {py_literal(data['ui'])}", ""]
    return "\n".join(out)
