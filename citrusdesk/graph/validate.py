"""Check a graph against the registry and the graph rules.

`validate` returns a normalized copy (config validated, defaults dropped) or raises
GraphError listing every problem it found, not just the first.

Two levels:
- structure (always): IDs, configs, ports, edge kinds and types, upper limits on
  inputs, approval rules, code functions, layout. A graph must pass these to be saved,
  so a half-built canvas graph can still be stored without losing anything.
- runnable (`runnable=True`, before a run): a start edge, required slots filled
  (an Agent's model), and every flow cycle passes a Loop or Router with an exit.
"""

from __future__ import annotations

import ast
import json
from collections import defaultdict
from typing import Any

from pydantic import ValidationError

from citrusdesk.graph import registry as reg
from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.graph.ids import END, RESERVED, START, id_problem
from citrusdesk.graph.migrate import migrate
from citrusdesk.graph.schema import ContainerDoc, EdgeDoc, GraphDoc, check_json_value, parse_doc

# Types whose flow outputs may close a cycle (each needs an exit leaving the cycle).
CYCLE_BREAKERS = {"flow.loop", "flow.router"}


def load_json(text: str) -> GraphDoc:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise GraphError([Issue("file", f"not valid JSON: {e.msg}", e.lineno)]) from None
    if not isinstance(data, dict):
        raise GraphError([Issue("file", "a graph file must hold a JSON object")])
    return load(data)


def load(data: dict[str, Any], runnable: bool = False) -> GraphDoc:
    return validate(parse_doc(migrate(data)), runnable=runnable)


def validate(doc: GraphDoc, runnable: bool = False) -> GraphDoc:
    issues: list[Issue] = []
    configs: dict[str, reg.ContainerType] = {}
    normalized: list[ContainerDoc] = []

    # ---- graph settings
    if problem := id_problem(doc.graph.id, "graph ID"):
        issues.append(Issue("graph.id", problem))

    # ---- containers
    seen: set[str] = set()
    for c in doc.containers:
        where = f"containers.{c.id}"
        if c.id in RESERVED:
            issues.append(Issue(where, f"{c.id!r} is reserved"))
            continue
        if problem := id_problem(c.id, "container ID"):
            issues.append(Issue(where, problem))
            continue
        if c.id in seen:
            issues.append(Issue(where, "duplicate container ID"))
            continue
        seen.add(c.id)
        cfg = _check_config(c, where, issues)
        if cfg is not None:
            configs[c.id] = cfg
            normalized.append(ContainerDoc(
                id=c.id, type=c.type, v=cfg.version,
                config=cfg.model_dump(mode="json", exclude_defaults=True),
            ))

    # ---- code functions
    for name, source in doc.code.items():
        if problem := _code_problem(name, source):
            issues.append(Issue(f"code.{name}", problem))
    for cid, cfg in configs.items():
        for ref in cfg.code_refs():
            if ref not in doc.code:
                issues.append(Issue(f"containers.{cid}.config", f"code function {ref!r} is not in the graph's code section"))

    # ---- edges
    _check_edges(doc, configs, seen, issues, runnable)

    # ---- layout
    for key in [*doc.ui.pos, *doc.ui.collapsed]:
        if key not in seen and key not in RESERVED:  # Start and End have places on the canvas too
            issues.append(Issue("ui", f"layout names unknown container {key!r}"))

    if issues:
        raise GraphError(issues)
    return doc.model_copy(update={"containers": normalized})


def _check_config(c: ContainerDoc, where: str, issues: list[Issue]) -> reg.ContainerType | None:
    try:
        cls = reg.get_type(c.type)
    except ValueError as e:
        issues.append(Issue(where, str(e)))
        return None
    config = dict(c.config)
    try:
        check_json_value(config, "config")
        if c.v > cls.version:
            raise ValueError(f"version {c.v} is newer than this CitrusDesk supports ({cls.version})")
        if c.v < cls.version:
            config = cls.migrate(config, c.v)
        return cls.model_validate(config)
    except ValidationError as e:
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"])
            issues.append(Issue(f"{where}.config{'.' + loc if loc else ''}", err["msg"]))
    except ValueError as e:
        issues.append(Issue(f"{where}.config", str(e)))
    return None


def _code_problem(name: str, source: str) -> str | None:
    if problem := id_problem(name, "code function name"):
        return problem
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return f"syntax error on line {e.lineno} of the function: {e.msg}"
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return "must be exactly one plain `def` function"
    fn = tree.body[0]
    if fn.name != name:
        return f"function is named {fn.name!r}, expected {name!r}"
    if fn.decorator_list:
        return "must not have decorators (the file adds @g.code itself)"
    if not source.startswith("def "):
        return "must start with 'def ' at column 0"
    return None


def _ports_of(cid: str, configs: dict[str, reg.ContainerType]) -> list[reg.Port] | None:
    if cid == START:
        return reg.START_PORTS
    if cid == END:
        return reg.END_PORTS
    cfg = configs.get(cid)
    return cfg.ports() if cfg is not None else None


def _check_edges(
    doc: GraphDoc, configs: dict[str, reg.ContainerType], ids: set[str], issues: list[Issue], runnable: bool
) -> None:
    edge_ids: set[str] = set()
    into: dict[tuple[str, str], list[EdgeDoc]] = defaultdict(list)

    for e in doc.edges:
        where = f"edges[{e.id}]"
        if e.id in edge_ids:
            issues.append(Issue(where, "duplicate edge"))
            continue
        edge_ids.add(e.id)
        (src, sport), (dst, dport) = e.src, e.dst
        if src == dst:
            issues.append(Issue(where, "an edge can't connect a container to itself"))
            continue
        ends_ok = True
        for cid in (src, dst):
            if cid not in ids and cid not in RESERVED:
                issues.append(Issue(where, f"unknown container {cid!r}"))
                ends_ok = False
        if not ends_ok:
            continue
        src_ports, dst_ports = _ports_of(src, configs), _ports_of(dst, configs)
        if src_ports is None or dst_ports is None:
            continue  # that container's config already failed
        sp = next((p for p in src_ports if p.name == sport and p.direction == "out"), None)
        dp = next((p for p in dst_ports if p.name == dport and p.direction == "in"), None)
        if sp is None:
            issues.append(Issue(where, f"{src!r} has no output port {sport!r}"))
        if dp is None:
            issues.append(Issue(where, f"{dst!r} has no input port {dport!r}"))
        if sp is None or dp is None:
            continue
        if not (sp.kind == dp.kind == e.kind):
            issues.append(Issue(where, f"edge kind {e.kind!r} joins a {sp.kind} port to a {dp.kind} port"))
            continue
        if e.kind == "data" and not reg.types_connect(sp.dtype, dp.dtype):
            issues.append(Issue(where, f"type {sp.dtype!r} can't connect to {dp.dtype!r}"))
        if e.kind == "slot" and sp.name != dp.name:
            issues.append(Issue(where, f"a {sp.name!r} output can't fill a {dp.name!r} slot"))
            continue
        _check_approval(e, where, configs, issues)
        into[(dst, dport)].append(e)

    # How many edges each input takes.
    for cid, cfg in configs.items():
        for p in cfg.ports():
            if p.direction != "in":
                continue
            n = len(into[(cid, p.name)])
            if p.kind == "slot":
                lo, hi = reg.SLOT_LIMITS[p.name]
                if runnable and n < lo:
                    issues.append(Issue(f"containers.{cid}", f"slot {p.name!r} needs {lo} edge(s), has {n}"))
                if hi is not None and n > hi:
                    issues.append(Issue(f"containers.{cid}", f"slot {p.name!r} takes at most {hi} edge(s), has {n}"))
            elif not p.many and n > 1:
                issues.append(Issue(f"containers.{cid}", f"input {p.name!r} takes one edge, has {n}"))

    if runnable:
        if _has_node_use(configs, doc) and not any(e.src[0] == START for e in doc.edges):
            issues.append(Issue("edges", f"no flow edge leaves {START!r}; the graph has nowhere to start"))
        _check_cycles(doc, configs, issues)


def _has_node_use(configs: dict[str, reg.ContainerType], doc: GraphDoc) -> bool:
    """True if some container acts as a node (not only as a resource behind a slot)."""
    slot_sources = {e.src[0] for e in doc.edges if e.kind == "slot"}
    return any(c.role == "node" or (c.role == "both" and cid not in slot_sources) for cid, c in configs.items())


def _check_approval(e: EdgeDoc, where: str, configs: dict[str, reg.ContainerType], issues: list[Issue]) -> None:
    is_tools_edge = e.kind == "slot" and e.dst[1] == "tools"
    if not is_tools_edge:
        if e.approval is not None:
            issues.append(Issue(where, "only slot edges into a 'tools' slot have an approval setting"))
        return
    src_cfg = configs.get(e.src[0])
    if src_cfg is not None and src_cfg.risk_class == "send" and e.approval != "always":
        issues.append(Issue(where, "tools that send, post or delete are fixed at approval 'always'"))


def _check_cycles(doc: GraphDoc, configs: dict[str, reg.ContainerType], issues: list[Issue]) -> None:
    """Every flow cycle must pass a Loop or Router that has an exit out of the cycle."""
    succ: dict[str, list[tuple[str, str]]] = defaultdict(list)  # node -> [(port, target)]
    for e in doc.edges:
        if e.kind == "flow":
            succ[e.src[0]].append((e.src[1], e.dst[0]))
    for scc in _strongly_connected(succ):
        if len(scc) == 1:
            continue  # self-edges are rejected elsewhere
        members = sorted(scc)
        breakers = [n for n in members if n in configs and configs[n].type_id in CYCLE_BREAKERS]
        if not breakers:
            issues.append(Issue("edges", f"flow cycle {members} has no Loop or Router; it would never end"))
            continue
        if not any(t not in scc for b in breakers for _, t in succ[b]):
            issues.append(Issue("edges", f"flow cycle {members} has no exit: connect a Loop's 'done' or a Router branch outside it"))


def _strongly_connected(succ: dict[str, list[tuple[str, str]]]) -> list[set[str]]:
    """Tarjan's algorithm, iterative (graphs can be large)."""
    nodes = set(succ) | {t for outs in succ.values() for _, t in outs}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    result: list[set[str]] = []
    counter = 0
    for root in sorted(nodes):
        if root in index:
            continue
        work = [(root, iter([t for _, t in succ.get(root, [])]))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter([t for _, t in succ.get(child, [])])))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = set()
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.add(w)
                    if w == node:
                        break
                result.append(comp)
    return result
