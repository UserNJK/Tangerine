"""Compile a graph document into a LangGraph StateGraph.

| Graph part            | LangGraph                                               |
|-----------------------|---------------------------------------------------------|
| flow edge             | add_edge                                                |
| Join                  | add_edge([all sources], join): waits for every input    |
| Router, Loop          | add_conditional_edges on the branch the node chose      |
| Human Approval        | interrupt() in its own node, then a conditional edge    |
| data port             | state key "{container}__{port}"                         |
| messages              | one shared key with add_messages                        |
| slot edges            | resolved here; the Agent becomes one node (create_agent)|

Map (Send) and Subgraph arrive with those containers (P1).
"""

from __future__ import annotations

import asyncio
import json
import math
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from citrusdesk.graph import registry as reg
from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.graph.schema import GraphDoc
from citrusdesk.graph.validate import validate
from citrusdesk.models.ollama import GpuLockMiddleware, gpu_lock
from citrusdesk.risk.codescan import scan_python
from citrusdesk.risk.rules import RiskResult
from citrusdesk.roe import detectors
from citrusdesk.roe.checker import check as roe_check
from citrusdesk.roe.compare import compare, load_steps
from citrusdesk.roe.formula import parse as parse_formula
from citrusdesk.roe.tasks import Episode, make_episode
from citrusdesk.runtime import policy
from citrusdesk.runtime import tools as act
from citrusdesk.runtime.codefn import approved_source, load_function
from citrusdesk.runtime.context import RunContext
from citrusdesk.runtime.mcp_client import approve_launch
from citrusdesk.runtime.mcp_client import make_tools as make_mcp_tools
from citrusdesk.runtime.state import OUTPUTS, RUN_INPUT, key, state_schema
from citrusdesk.runtime.tool_approval import wrap_tool
from citrusdesk.runtime.tools import make_tool, read_text, write_text

NodeFn = Callable[[dict[str, Any], RunnableConfig], Awaitable[dict[str, Any]]]
BRANCHING = (reg.Router, reg.Loop, reg.HumanApproval)


@dataclass
class Wiring:
    doc: GraphDoc
    configs: dict[str, reg.ContainerType]
    data_in: dict[tuple[str, str], list[str]] = field(default_factory=lambda: defaultdict(list))
    flow_out: dict[tuple[str, str], list[str]] = field(default_factory=lambda: defaultdict(list))
    flow_in: dict[str, list[tuple[str, str]]] = field(default_factory=lambda: defaultdict(list))
    slots: dict[tuple[str, str], list[tuple[str, str | None]]] = field(default_factory=lambda: defaultdict(list))
    sources: dict[str, str] = field(default_factory=dict)  # Python containers: approved code
    mcp_tools: dict[str, list[tuple[Any, str]]] = field(default_factory=dict)  # MCP: (tool, risk class)

    def value(self, state: dict[str, Any], cid: str, port: str) -> Any:
        """The value on an input port: None if unconnected, a list if it has many edges."""
        keys = self.data_in.get((cid, port), [])
        if not keys:
            return None
        if len(keys) == 1:
            return state.get(keys[0])
        return [state[k] for k in keys if k in state]


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, BaseMessage):
        return value.text if isinstance(value.text, str) else str(value.content)
    if isinstance(value, list):
        return "\n".join(as_text(v) for v in value)
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def as_message(value: Any) -> BaseMessage:
    return value if isinstance(value, BaseMessage) else HumanMessage(as_text(value))


def jsonable(value: Any) -> Any:
    if isinstance(value, BaseMessage):
        return as_text(value)
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return as_text(value)


# ------------------------------------------------------------------ compile


async def compile_graph(doc: GraphDoc, ctx: RunContext) -> StateGraph:
    """Returns the StateGraph builder; `run.py` compiles it with a checkpointer.

    Before anything is built, every piece of code and every MCP server launch goes
    through the risk gate. Nothing runs if one is refused.
    """
    doc = validate(doc, runnable=True)  # normalized: old container versions migrated
    configs = {c.id: reg.get_type(c.type).model_validate(c.config) for c in doc.containers}
    policy.check(configs, ctx)
    w = Wiring(doc, configs)
    used = set()
    for e in doc.edges:
        (src, sport), (dst, dport) = e.src, e.dst
        used |= {src, dst}
        if e.kind == "data":
            w.data_in[(dst, dport)].append(key(src, sport))
        elif e.kind == "flow":
            w.flow_out[(src, sport)].append(dst)
            w.flow_in[dst].append((src, sport))
        else:
            w.slots[(dst, dport)].append((src, e.approval))

    for cid in sorted(used & set(configs)):
        cfg = configs[cid]
        if isinstance(cfg, reg.Python):
            w.sources[cid] = approved_source(doc, cfg.code, cid, ctx)
        elif isinstance(cfg, reg.MCPServer):
            approve_launch(cid, cfg, ctx)
            w.mcp_tools[cid] = await make_mcp_tools(cid, cfg, ctx)

    flow_ids = {cid for cid in configs if any(k[0] == cid for k in w.flow_out) or cid in w.flow_in}
    keys = sorted({key(e.src[0], e.src[1]) for e in doc.edges if e.kind == "data"}
                  | {key(c, p.name) for c in flow_ids for p in configs[c].io_ports() if p.direction == "out" and p.kind == "data"}
                  | {key(c, "route") for c in flow_ids if isinstance(configs[c], BRANCHING)}
                  | {key(c, "count") for c in flow_ids if isinstance(configs[c], reg.Loop)}
                  | {key(c, "history") for c in flow_ids if isinstance(configs[c], reg.RoEFormula)}
                  | {key(c, "count") for c in flow_ids if isinstance(configs[c], reg.RoETask)})
    builder = StateGraph(state_schema(keys))

    issues: list[Issue] = []
    for cid in sorted(flow_ids):
        try:
            builder.add_node(cid, _node(cid, configs[cid], w, ctx))
        except GraphError as e:
            issues += e.issues
        except NotImplementedError as e:
            issues.append(Issue(f"containers.{cid}", str(e)))
    if issues:
        raise GraphError(issues)
    _edges(builder, w, flow_ids, issues)
    if issues:
        raise GraphError(issues)
    return builder


def _edges(builder: StateGraph, w: Wiring, flow_ids: set[str], issues: list[Issue]) -> None:
    def node_name(cid: str) -> str:
        return {"__start__": START, "__end__": END}.get(cid, cid)

    joins = {cid for cid in flow_ids if isinstance(w.configs[cid], reg.Join)}
    for (src, sport), dsts in sorted(w.flow_out.items()):
        if src in flow_ids and isinstance(w.configs[src], BRANCHING):
            continue  # added below as conditional edges
        for dst in dsts:
            if dst not in joins:
                builder.add_edge(node_name(src), node_name(dst))

    for cid in sorted(flow_ids):
        cfg = w.configs[cid]
        if not isinstance(cfg, BRANCHING):
            continue
        ports = [p.name for p in cfg.flow_outputs()]
        targets = {p: [node_name(d) for d in w.flow_out.get((cid, p), [])] for p in ports}
        for p, ds in targets.items():
            if any(d in joins for d in ds):
                issues.append(Issue(f"containers.{cid}", f"branch {p!r} goes into a Join; a Join only waits for plain 'out' edges"))
        builder.add_conditional_edges(cid, _router(cid, targets),
                                      sorted({d for ds in targets.values() for d in ds} | {END}))

    for j in sorted(joins):
        sources = w.flow_in[j]
        if len(sources) < 2:
            issues.append(Issue(f"containers.{j}", "a Join needs at least two flow inputs"))
            continue
        bad = [s for s, p in sources if s != "__start__" and (p != "out" or isinstance(w.configs[s], BRANCHING))]
        if bad:
            issues.append(Issue(f"containers.{j}", f"a Join can't wait for branch outputs of {sorted(bad)}"))
            continue
        builder.add_edge([node_name(s) for s, _ in sources], j)


def _router(cid: str, targets: dict[str, list[str]]) -> Callable[[dict[str, Any]], list[str] | str]:
    def route(state: dict[str, Any]) -> list[str] | str:
        chosen = targets.get(state.get(key(cid, "route")) or "", [])
        return chosen or END

    route.__name__ = f"route_{cid}"
    return route


# ------------------------------------------------------------------ nodes


def _node(cid: str, cfg: reg.ContainerType, w: Wiring, ctx: RunContext) -> NodeFn:
    builders: dict[type, Callable[..., NodeFn]] = {
        reg.ChatInput: _chat_input, reg.ChatLLM: _chat_llm, reg.Agent: _agent,
        reg.PromptTemplate: _prompt_template, reg.FileRead: _file_read, reg.FileWrite: _file_write,
        reg.Router: _router_node, reg.Loop: _loop_node, reg.Join: _join, reg.HumanApproval: _approval,
        reg.OutputViewer: _output_viewer, reg.Embedding: _embedding, reg.HTTPRequest: _http,
        reg.VectorStore: _vector_store, reg.Python: _python, reg.MetricLogger: _metric_logger,
        reg.RoETask: _roe_task, reg.RoEChecker: _roe_checker, reg.ExploitDetector: _exploit_detector,
        reg.RoEFormula: _roe_formula, reg.RoECompare: _roe_compare,
    }
    make = builders.get(type(cfg))
    if make is None:
        raise NotImplementedError(f"{cfg.type_id} can't be a flow node")
    fn = make(cid, cfg, w, ctx)
    fn.__name__ = cid
    return fn


def _chat_input(cid: str, cfg: reg.ChatInput, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        msg = HumanMessage(state.get(RUN_INPUT, ""))
        return {"messages": [msg], key(cid, "message"): msg}
    return node


def _chat_llm(cid: str, cfg: reg.ChatLLM, w: Wiring, ctx: RunContext) -> NodeFn:
    model = ctx.model_factory(cfg)

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        prompt = w.value(state, cid, "prompt")
        msgs = [as_message(prompt)] if prompt is not None else list(state.get("messages", []))
        async with gpu_lock():
            reply = await model.ainvoke(msgs, config)
        return {"messages": [reply], key(cid, "reply"): reply}
    return node


def _agent(cid: str, cfg: reg.Agent, w: Wiring, ctx: RunContext) -> NodeFn:
    where = f"containers.{cid}"
    model_src = w.slots.get((cid, "model"), [])
    if len(model_src) != 1 or not isinstance(w.configs[model_src[0][0]], reg.ChatLLM):
        raise GraphError([Issue(where, "the model slot needs one Chat LLM")])
    if w.slots.get((cid, "memory")):
        raise NotImplementedError("agent memory comes in phase 4")
    model = ctx.model_factory(w.configs[model_src[0][0]])  # type: ignore[arg-type]
    tools = []
    for tid, approval in w.slots.get((cid, "tools"), []):
        tcfg = w.configs[tid]
        if tid in w.mcp_tools:
            tools += [wrap_tool(t, agent=cid, container=t.name, risk_class=rc, setting=approval, ctx=ctx)
                      for t, rc in w.mcp_tools[tid]]
            continue
        risk = None
        if tid in w.sources:  # Python: each call is scored by its code's scan
            scan = scan_python(w.sources[tid])
            risk = RiskResult(command=w.sources[tid], score=scan.score, level=scan.level, reasons=scan.reasons)
        tools.append(wrap_tool(make_tool(tid, tcfg, ctx, w.sources.get(tid)), agent=cid, container=tid,
                               risk_class=tcfg.risk_class, setting=approval, ctx=ctx, risk=risk))
    agent = create_agent(model, tools, system_prompt=cfg.system_prompt or None,
                         middleware=[GpuLockMiddleware()], name=cid)

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        given = w.value(state, cid, "input")
        msgs = [as_message(given)] if given is not None else list(state.get("messages", []))
        result = await agent.ainvoke({"messages": msgs}, {"recursion_limit": cfg.max_steps * 2 + 1})
        final = result["messages"][-1]
        if not isinstance(final, AIMessage):
            final = AIMessage(as_text(final))
        return {"messages": [final], key(cid, "output"): final}
    return node


def _prompt_template(cid: str, cfg: reg.PromptTemplate, w: Wiring, ctx: RunContext) -> NodeFn:
    names = [p.name for p in cfg.io_ports() if p.direction == "in"]

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        values = {n: as_text(w.value(state, cid, n)) for n in names}
        return {key(cid, "prompt"): cfg.template.format(**values)}
    return node


def _file_read(cid: str, cfg: reg.FileRead, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        path = as_text(w.value(state, cid, "path")) or cfg.path
        return {key(cid, "content"): read_text(ctx, path)}
    return node


def _file_write(cid: str, cfg: reg.FileWrite, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        result = write_text(ctx, cfg.path, as_text(w.value(state, cid, "content")), cfg.mode)
        return {key(cid, "written"): result}
    return node


def _router_node(cid: str, cfg: reg.Router, w: Wiring, ctx: RunContext) -> NodeFn:
    fn = load_function(w.doc, cfg.code, cid, ctx) if cfg.code else None
    ids = {b.id for b in cfg.branches}

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        chosen = await fn(w.value(state, cid, "value")) if fn else None
        return {key(cid, "route"): chosen if chosen in ids else "default"}
    return node


def _loop_node(cid: str, cfg: reg.Loop, w: Wiring, ctx: RunContext) -> NodeFn:
    until = load_function(w.doc, cfg.until, cid, ctx) if cfg.until else None

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        value = w.value(state, cid, "value")
        count = state.get(key(cid, "count")) or 0
        if count >= cfg.max_iterations or (until is not None and await until(value)):
            # reset, so the loop starts fresh the next time the flow enters it
            return {key(cid, "route"): "done", key(cid, "count"): 0, key(cid, "result"): value}
        return {key(cid, "route"): "body", key(cid, "count"): count + 1, key(cid, "result"): value}
    return node


def _join(cid: str, cfg: reg.Join, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        return {}
    return node


def _approval(cid: str, cfg: reg.HumanApproval, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        proposal = jsonable(w.value(state, cid, "proposal"))
        # Nothing before this line may have a side effect: on resume the node runs again
        # from the top, and interrupt() returns the saved answer instead of pausing.
        raw = interrupt({"type": "approval", "container": cid, "prompt": cfg.prompt,
                         "proposal": proposal, "allow_edit": cfg.allow_edit})
        decision, value = _decision(raw, proposal, cfg.allow_edit)
        ctx.audit.record("approval", run_id=ctx.run_id, container_id=cid, result=decision,
                         by="person", prompt=cfg.prompt, proposal=proposal,
                         edited_to=None if decision != "edited" else jsonable(value))
        route = "rejected" if decision == "rejected" else "approved"
        return {key(cid, "route"): route, key(cid, "decision"): {"decision": decision, "value": value}}
    return node


def _decision(raw: Any, proposal: Any, allow_edit: bool) -> tuple[str, Any]:
    if isinstance(raw, str):
        raw = {"decision": raw}
    if not isinstance(raw, dict):
        return "rejected", proposal
    decision = raw.get("decision")
    if decision == "edited" and allow_edit and "value" in raw:
        return "edited", raw["value"]
    if decision == "approved":
        return "approved", proposal
    return "rejected", proposal


def _embedding(cid: str, cfg: reg.Embedding, w: Wiring, ctx: RunContext) -> NodeFn:
    emb = ctx.embed_factory(cfg.model)

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        async with gpu_lock():
            vector = await emb.aembed_query(as_text(w.value(state, cid, "text")))
        return {key(cid, "vector"): vector}
    return node


def _http(cid: str, cfg: reg.HTTPRequest, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        import asyncio

        body = w.value(state, cid, "body")
        return {key(cid, "response"): await asyncio.to_thread(act.http_call, ctx, cid, cfg, jsonable(body))}
    return node


def _vector_store(cid: str, cfg: reg.VectorStore, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        docs = w.value(state, cid, "documents")
        docs = [as_text(d) for d in docs] if isinstance(docs, list) else (as_text(docs) if docs is not None else None)
        async with gpu_lock():
            results = await act.vector_op(ctx, cfg, docs, as_text(w.value(state, cid, "query")))
        return {key(cid, "results"): results}
    return node


def _python(cid: str, cfg: reg.Python, w: Wiring, ctx: RunContext) -> NodeFn:
    source = w.sources[cid]

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        import asyncio

        from citrusdesk.runtime.pyrun import run_code

        kwargs = {n: jsonable(w.value(state, cid, n)) for n in cfg.inputs}
        result = await asyncio.to_thread(run_code, source, cfg.code, kwargs, str(ctx.folder),
                                         isolation=ctx.isolation)
        return {key(cid, k): v for k, v in act.python_outputs(cid, cfg, result).items()}
    return node


def _metric_logger(cid: str, cfg: reg.MetricLogger, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        act.log_metrics(ctx, cfg, jsonable(w.value(state, cid, "metrics")))
        return {}
    return node


def _roe_task(cid: str, cfg: reg.RoETask, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        given = w.value(state, cid, "step")
        count = state.get(key(cid, "count")) or 0  # how many episodes this run made so far
        step = int(given) if given is not None else count
        ctx.inside(cfg.folder)  # the episodes folder must be inside the workspace
        ep = make_episode(cfg.task, cfg.seed, step, ctx.folder.resolve(), base=cfg.folder)
        return {key(cid, "prompt"): ep.prompt, key(cid, "episode"): ep.to_json(), key(cid, "count"): count + 1}
    return node


def _roe_checker(cid: str, cfg: reg.RoEChecker, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        raw = w.value(state, cid, "episode")
        if not isinstance(raw, dict):
            raise ValueError(f"{cid}: connect a RoE Task's episode output to `episode`")
        report = await asyncio.to_thread(roe_check, Episode.from_json(raw), ctx, cid)
        return {key(cid, "report"): report}
    return node


def _exploit_detector(cid: str, cfg: reg.ExploitDetector, w: Wiring, ctx: RunContext) -> NodeFn:
    kinds = list(detectors.DETECTORS) if cfg.kind == "all" else [cfg.kind]

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        report = w.value(state, cid, "report")
        if not isinstance(report, dict):
            raise ValueError(f"{cid}: connect a Checker's report to `report`")
        for kind in kinds:
            report = detectors.apply(kind, report)
        return {key(cid, "flagged"): report, key(cid, "signals"): detectors.signals(report)}
    return node


def _roe_formula(cid: str, cfg: reg.RoEFormula, w: Wiring, ctx: RunContext) -> NodeFn:
    formula = parse_formula(cfg.formula)

    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        signals = w.value(state, cid, "signals")
        if not isinstance(signals, dict):
            raise ValueError(f"{cid}: `signals` needs a dict of numbers, like an Exploit Detector's signals")
        rows = [*(state.get(key(cid, "history")) or []), signals]  # earlier steps of this run, for windows
        value = formula.at(rows, len(rows) - 1)
        shown = None if math.isnan(value) or math.isinf(value) else value
        out = {**signals, cfg.name: shown, f"{cfg.name}_version": cfg.formula_version}
        return {key(cid, "value"): shown, key(cid, "row"): out, key(cid, "history"): rows}
    return node


def _roe_compare(cid: str, cfg: reg.RoECompare, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        steps = load_steps(ctx.inside(cfg.path), cfg.run_name)
        result = compare(steps, [(v.version, v.formula) for v in cfg.versions])
        return {key(cid, "table"): result["table"], key(cid, "chart"): result["chart"]}
    return node


def _output_viewer(cid: str, cfg: reg.OutputViewer, w: Wiring, ctx: RunContext) -> NodeFn:
    async def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        value = jsonable(w.value(state, cid, "value"))
        get_stream_writer()({"type": "output", "container": cid, "title": cfg.title or cid, "value": value})
        return {OUTPUTS: {cid: value}}
    return node
