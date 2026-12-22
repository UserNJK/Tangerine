"""Hypothesis strategies for random valid graphs (structure-level valid)."""

from __future__ import annotations

import keyword

from hypothesis import strategies as st

from citrusdesk.graph import registry as reg
from citrusdesk.graph.ids import END, START, id_problem
from citrusdesk.graph.registry import ALL_TYPES

# Any text, including quotes, backslashes, newlines and non-ASCII letters.
TEXT = st.text(st.characters(blacklist_categories=("Cs",)), max_size=30)
IDENT = st.from_regex(r"[a-z][a-z0-9]{0,6}(_[a-z0-9]{1,4})?", fullmatch=True).filter(
    lambda s: id_problem(s) is None and not keyword.iskeyword(s)
)
JSON_SCALAR = st.none() | st.booleans() | st.integers(-10**12, 10**12) | TEXT | st.floats(
    allow_nan=False, allow_infinity=False, width=64
)
JSON = st.recursive(JSON_SCALAR, lambda inner: st.lists(inner, max_size=3) | st.dictionaries(TEXT, inner, max_size=3), max_leaves=6)

CODE_TEMPLATES = [
    "def {name}(value):\n    return value",
    "def {name}(value):\n    # {comment}\n    x = {lit!r}\n\n    return x  # tail",
    "def {name}(value, *, n=3):\n\tif value:\n\t\treturn {lit!r}\n\treturn None",
    'def {name}(value):\n    """{comment}"""\n    import re\n    return re.sub("a", "b", str(value))',
]


def _config(t: type[reg.ContainerType], code_names: list[str]):
    """Strategy for a valid config dict of type t."""
    fields: dict = {}
    name = t.__name__
    if name == "Agent":
        fields = {"system_prompt": TEXT, "max_steps": st.integers(1, 100)}
    elif name == "ChatLLM":
        fields = {"model": TEXT, "temperature": st.floats(0, 2, allow_nan=False), "json_mode": st.booleans(),
                  "backend": st.sampled_from(["local", "colab"])}
    elif name == "PromptTemplate":
        fields = {"template": st.lists(IDENT.filter(lambda v: v != "prompt"), max_size=3).map(
            lambda vs: " ".join("{%s} and text" % v for v in vs))}
    elif name == "MCPServer":
        fields = {"command": TEXT, "args": st.lists(TEXT, max_size=3), "env": st.dictionaries(TEXT, TEXT, max_size=2),
                  "allow": st.lists(TEXT, max_size=3), "snapshot": st.lists(st.dictionaries(TEXT, JSON, max_size=3), max_size=2)}
    elif name == "HTTPRequest":
        fields = {"url": TEXT, "method": st.sampled_from(["GET", "POST", "DELETE"]), "headers": st.dictionaries(TEXT, TEXT, max_size=3)}
    elif name in ("Python", "Router", "Loop") and code_names:
        code = st.sampled_from(code_names)
        if name == "Python":
            fields = {"code": code, "inputs": st.lists(IDENT.filter(lambda v: v not in ("in", "out", "tools")), min_size=1, max_size=3, unique=True),
                      "outputs": st.just(["result"])}
        elif name == "Router":
            fields = {"code": code, "branches": st.lists(IDENT.filter(lambda v: v not in ("in", "value", "default")),
                                                         max_size=3, unique=True).map(lambda ids: [{"id": i, "label": i.upper()} for i in ids])}
        else:
            fields = {"until": code, "max_iterations": st.integers(1, 50)}
    elif name == "FileWrite":
        fields = {"path": TEXT, "mode": st.sampled_from(["overwrite", "append"])}
    return st.fixed_dictionaries({}, optional=fields)


def _python_inputs_ok(cfg: dict) -> bool:
    ins = cfg.get("inputs", ["value"])
    outs = cfg.get("outputs", ["result"])
    return not set(ins) & set(outs)


@st.composite
def graphs(draw) -> dict:
    code_names = draw(st.lists(IDENT, max_size=3, unique=True))
    code = {
        n: draw(st.sampled_from(CODE_TEMPLATES)).format(name=n, comment=draw(st.from_regex(r"[a-zA-Z ]{0,20}", fullmatch=True)),
                                                         lit=draw(TEXT))
        for n in code_names
    }
    ids = draw(st.lists(IDENT, max_size=8, unique=True))
    containers = []
    for cid in ids:
        t = draw(st.sampled_from(ALL_TYPES))
        cfg = draw(_config(t, code_names))
        if t.__name__ == "Python" and not _python_inputs_ok(cfg):
            cfg.pop("outputs", None)
            cfg["inputs"] = ["value"]
        if t.__name__ in ("Python", "Router") and not code_names:
            t = reg.OutputViewer
            cfg = {}
        containers.append({"id": cid, "type": t.type_id, "v": 1, "config": cfg})

    # Edges: only between compatible ports, respecting input limits.
    objs = {c["id"]: reg.get_type(c["type"]).model_validate(c["config"]) for c in containers}
    ports = {cid: o.ports() for cid, o in objs.items()}
    ports[START], ports[END] = reg.START_PORTS, reg.END_PORTS
    outs = [(cid, p) for cid, ps in ports.items() for p in ps if p.direction == "out"]
    ins = [(cid, p) for cid, ps in ports.items() for p in ps if p.direction == "in"]
    edges, used, seen = [], {}, set()
    for _ in range(draw(st.integers(0, 25))):
        if not outs or not ins:
            break
        kind = draw(st.sampled_from(["flow", "data", "slot"]))
        k_outs = [x for x in outs if x[1].kind == kind]
        k_ins = [x for x in ins if x[1].kind == kind]
        if not k_outs or not k_ins:
            continue
        s_cid, sp = draw(st.sampled_from(k_outs))
        d_cid, dp = draw(st.sampled_from(k_ins))
        if s_cid == d_cid or sp.kind != dp.kind:
            continue
        if sp.kind == "data" and not reg.types_connect(sp.dtype, dp.dtype):
            continue
        if sp.kind == "slot" and sp.name != dp.name:
            continue
        key = (sp.kind, s_cid, sp.name, d_cid, dp.name)
        if key in seen:
            continue
        n = used.get((d_cid, dp.name), 0)
        limit = reg.SLOT_LIMITS[dp.name][1] if dp.kind == "slot" else (None if dp.many else 1)
        if limit is not None and n >= limit:
            continue
        seen.add(key)
        used[(d_cid, dp.name)] = n + 1
        edge = {"kind": sp.kind, "from": [s_cid, sp.name], "to": [d_cid, dp.name]}
        if sp.kind == "slot" and dp.name == "tools":
            approval = draw(st.sampled_from([None, "never", "by_risk", "always"]))
            if objs[s_cid].risk_class == "send":
                approval = "always"
            if approval:
                edge["approval"] = approval
        edges.append(edge)

    pos = {cid: draw(st.tuples(st.integers(-5000, 5000), st.integers(-5000, 5000)).map(list))
           for cid in ids if draw(st.booleans())}
    return {
        "schema": "citrusdesk.graph/v1",
        "graph": {"id": draw(IDENT), "recursion_limit": draw(st.integers(1, 1000))},
        "containers": containers,
        "edges": edges,
        "code": code,
        "ui": {
            "pos": pos,
            "collapsed": draw(st.lists(st.sampled_from(ids), unique=True)) if ids else [],
            "viewport": [draw(st.floats(-1e4, 1e4, allow_nan=False)), draw(st.floats(-1e4, 1e4, allow_nan=False)),
                         draw(st.floats(0.1, 4, allow_nan=False))],
        },
    }
