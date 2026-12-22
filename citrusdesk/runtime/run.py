"""Run a compiled graph: checkpoints, live events, pause and resume, budgets, run log.

    result = await run_graph(doc, ctx, input="hello", db=folder / "runs.sqlite")
    while result.status == "waiting":
        answers = {i["id"]: ask_person(i["value"]) for i in result.interrupts}
        result = await run_graph(doc, ctx, resume=answers, thread_id=result.thread_id, db=...)

Events go to `on_event` (later: pushed to the canvas through the js_api bridge) and,
one JSON line each, to the run log.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.messages import BaseMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from citrusdesk.graph.schema import GraphDoc
from citrusdesk.runtime.compiler import compile_graph, jsonable
from citrusdesk.runtime.context import RunContext
from citrusdesk.runtime.state import OUTPUTS, RUN_INPUT

STREAM_MODES = ["tasks", "updates", "messages", "custom"]


@dataclass
class RunResult:
    thread_id: str
    status: str  # "done", "waiting" (paused for a person) or "failed"
    outputs: dict[str, Any] = field(default_factory=dict)
    interrupts: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    state: dict[str, Any] = field(default_factory=dict)


def _event(ns: tuple[str, ...], mode: str, data: Any) -> dict[str, Any]:
    ev: dict[str, Any] = {"time": round(time.time(), 3), "mode": mode, "path": list(ns)}
    if mode == "messages":
        chunk, meta = data
        ev.update(node=meta.get("langgraph_node"), text=chunk.text if isinstance(chunk.text, str) else "",
                  kind=type(chunk).__name__)
        if getattr(chunk, "name", None):
            ev["name"] = chunk.name
    elif mode == "tasks":  # start and end of each container, so the canvas can light it up
        ended = "input" not in data
        ev.update(node=data.get("name"), phase="end" if ended else "start",
                  error=str(data["error"]) if ended and data.get("error") else None)
    elif mode == "updates":
        ev["updates"] = {node: _plain(upd) for node, upd in (data or {}).items()}
    else:
        ev["data"] = _plain(data)
    return ev


def _plain(value: Any) -> Any:
    if isinstance(value, BaseMessage):
        return {"calls": getattr(value, "tool_calls", []), "type": value.type, "text": value.text if isinstance(value.text, str) else str(value.content)}
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return jsonable(value)


async def run_graph(
    doc: GraphDoc,
    ctx: RunContext,
    *,
    db: Path,
    input: str | None = None,
    resume: Any = None,
    thread_id: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    log_path: Path | None = None,
    time_budget: float | None = None,
) -> RunResult:
    """Start a run (`input`) or resume a paused one (`resume` + `thread_id`)."""
    if (input is None) == (resume is None):
        raise ValueError("give either input (new run) or resume (paused run)")
    if resume is not None and thread_id is None:
        raise ValueError("resume needs the thread_id of the paused run")
    thread_id = thread_id or uuid.uuid4().hex
    builder = await compile_graph(doc, ctx)
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id},
                              "recursion_limit": doc.graph.recursion_limit}
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path, "a", encoding="utf-8") if log_path else None  # noqa: SIM115

    loops = {c.id: c.config.get("max_iterations", 10) for c in doc.containers if c.type == "flow.loop"}
    chat_inputs = {c.id for c in doc.containers if c.type == "io.chat_input"}

    def emit(ev: dict[str, Any]) -> None:
        ev["run_id"] = ctx.run_id
        if ev["mode"] == "updates" and not ev["path"]:
            for node, update in ev["updates"].items():
                if isinstance(update, dict):
                    if node in loops and (count := update.get(node + "__count")):
                        ev.update(step=count, total=loops[node])
        if log:
            log.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
            log.flush()
        if on_event:
            on_event(ev)

    db.parent.mkdir(parents=True, exist_ok=True)
    try:
        async with AsyncSqliteSaver.from_conn_string(str(db)) as saver:
            app = builder.compile(checkpointer=saver)
            first = {RUN_INPUT: input, "messages": []} if input is not None else Command(resume=resume)
            emit({"time": round(time.time(), 3), "mode": "run", "status": "started" if input is not None else "resumed",
                  "thread_id": thread_id, "run_id": ctx.run_id})
            try:
                async with asyncio.timeout(time_budget):
                    async for ns, mode, data in app.astream(first, config, stream_mode=STREAM_MODES, subgraphs=True):
                        event = _event(ns, mode, data)
                        if mode == "tasks" and not ns and isinstance(data.get("input"), dict):
                            state = data["input"]
                            event["inputs"] = {
                                edge.dst[1]: _plain(state.get("__".join(edge.src)))
                                for edge in doc.edges if edge.kind == "data" and edge.dst[0] == event["node"]
                            }
                            if event["node"] in chat_inputs:
                                event["inputs"]["message"] = state.get(RUN_INPUT)
                        emit(event)
            except GraphRecursionError:
                return _finish(emit, RunResult(thread_id, "failed", error=(
                    f"stopped after {doc.graph.recursion_limit} steps (the graph's recursion_limit)")))
            except TimeoutError:
                return _finish(emit, RunResult(thread_id, "failed", error=f"stopped: time budget of {time_budget}s used up"))
            except Exception as e:  # noqa: BLE001 - a failing container ends the run, with the reason logged
                return _finish(emit, RunResult(thread_id, "failed", error=f"{type(e).__name__}: {e}"))
            snap = await app.aget_state(config)
            interrupts = [{"id": i.id, "value": i.value} for i in snap.interrupts]
            values = dict(snap.values)
            return _finish(emit, RunResult(thread_id, "waiting" if interrupts else "done",
                                           outputs=dict(values.get(OUTPUTS, {})), interrupts=interrupts,
                                           state=_plain(values)))
    finally:
        if log:
            log.close()


def _finish(emit: Callable[[dict[str, Any]], None], result: RunResult) -> RunResult:
    emit({"time": round(time.time(), 3), "mode": "run", "status": result.status, "thread_id": result.thread_id,
          "error": result.error, "interrupts": _plain(result.interrupts)})
    return result
