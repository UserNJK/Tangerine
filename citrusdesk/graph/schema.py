"""The `citrusdesk.graph/v1` document and its canonical JSON form.

The JSON file is the master copy. `dump_json` writes it in one canonical form:
containers sorted by ID, edges by their computed ID, code by name, keys in a fixed
order, config without default values. The same graph always gives the same bytes.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.graph.ids import edge_id

SCHEMA = "citrusdesk.graph/v1"
EdgeKind = Literal["flow", "data", "slot"]
Approval = Literal["never", "by_risk", "always"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)


class GraphSettings(_Strict):
    id: str
    recursion_limit: int = Field(ge=1)


class ContainerDoc(_Strict):
    id: str
    type: str
    v: int = Field(ge=1)
    config: dict[str, Any] = {}


class _Lists(BaseModel):
    # JSON has no tuples, so these models accept lists for their tuple fields.
    model_config = ConfigDict(extra="forbid", strict=False, populate_by_name=True)


class EdgeDoc(_Lists):
    kind: EdgeKind
    src: tuple[str, str] = Field(alias="from")
    dst: tuple[str, str] = Field(alias="to")
    approval: Approval | None = None  # slot edges into an Agent's `tools` only

    @property
    def id(self) -> str:
        return edge_id(self.kind, *self.src, *self.dst)


class UiDoc(_Lists):
    pos: dict[str, tuple[int, int]] = {}
    collapsed: list[str] = []
    viewport: tuple[float, float, float] = (0.0, 0.0, 1.0)


class GraphDoc(_Strict):
    schema_: Literal["citrusdesk.graph/v1"] = Field(SCHEMA, alias="schema")
    graph: GraphSettings
    containers: list[ContainerDoc] = []
    edges: list[EdgeDoc] = []
    code: dict[str, str] = {}
    ui: UiDoc = UiDoc()

    @field_validator("code")
    @classmethod
    def _one_newline_style(cls, v: dict[str, str]) -> dict[str, str]:
        return {k: s.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") for k, s in v.items()}


def check_json_value(value: Any, where: str) -> None:
    """Config values must be plain JSON: no NaN, infinity, tuples, sets or bytes."""
    if value is None or isinstance(value, (bool, int, str)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{where}: {value} is not allowed (NaN and infinity are not JSON)")
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            check_json_value(item, f"{where}[{i}]")
        return
    if isinstance(value, dict):
        for k, item in value.items():
            if not isinstance(k, str):
                raise ValueError(f"{where}: dict keys must be strings, got {k!r}")
            check_json_value(item, f"{where}.{k}")
        return
    raise ValueError(f"{where}: {type(value).__name__} values are not allowed (use JSON types)")


def parse_doc(data: dict[str, Any]) -> GraphDoc:
    """Build a GraphDoc from plain data, turning Pydantic errors into GraphError."""
    try:
        return GraphDoc.model_validate(data)
    except ValidationError as e:
        raise GraphError([
            Issue(".".join(str(p) for p in err["loc"]) or "graph", err["msg"]) for err in e.errors()
        ]) from None


def _sorted_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _sorted_keys(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [_sorted_keys(v) for v in value]
    return value


def canonical_data(doc: GraphDoc) -> dict[str, Any]:
    """The document as plain data in canonical order. Assumes `config` is normalized."""
    out: dict[str, Any] = {
        "schema": SCHEMA,
        "graph": {"id": doc.graph.id, "recursion_limit": doc.graph.recursion_limit},
        "containers": [
            {"id": c.id, "type": c.type, "v": c.v, "config": _sorted_keys(c.config)}
            for c in sorted(doc.containers, key=lambda c: c.id)
        ],
        "edges": [],
        "code": {name: doc.code[name] for name in sorted(doc.code)},
        "ui": {
            "pos": {k: list(doc.ui.pos[k]) for k in sorted(doc.ui.pos)},
            "collapsed": sorted(doc.ui.collapsed),
            "viewport": [float(x) for x in doc.ui.viewport],
        },
    }
    for e in sorted(doc.edges, key=lambda e: e.id):
        edge: dict[str, Any] = {"kind": e.kind, "from": list(e.src), "to": list(e.dst)}
        if e.approval is not None:
            edge["approval"] = e.approval
        out["edges"].append(edge)
    return out


def dump_json(doc: GraphDoc) -> str:
    return json.dumps(canonical_data(doc), indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def graph_hash(doc: GraphDoc) -> str:
    """Short hash of the canonical JSON, used by the drift check."""
    return hashlib.sha256(dump_json(doc).encode("utf-8")).hexdigest()[:16]
