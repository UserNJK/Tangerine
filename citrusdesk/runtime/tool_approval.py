"""Approval for tools that run inside an Agent.

A tool in an Agent's tools slot runs inside the agent node, so no Human Approval
container can sit in front of it. Instead every tool is wrapped: the wrapper asks
(LangGraph `interrupt()`), and only then, in the same function, runs the tool.

Why that order matters: when a paused run resumes, LangGraph runs the interrupted
function again from its top. `interrupt()` then returns the saved answer instead of
pausing, and the tool runs once. Anything done *before* `interrupt()` would run twice,
so nothing with a side effect happens before it.

We use our own wrapper instead of LangChain's HumanInTheLoopMiddleware so that every
decision goes through the same Gate as everything else: risk classes, "always allow"
only for low and medium, one-time approvals for high and critical, and the audit log.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt

from citrusdesk.risk.approve import Answer, Gate, NotApproved, Request
from citrusdesk.risk.rules import RiskResult
from citrusdesk.runtime.context import RunContext


def _ask(req: Request) -> Answer:
    """Pause the run and wait for a person. Returns their answer on resume."""
    raw = interrupt({
        "type": "tool_approval",
        "agent": req.container_id,
        "tool": req.tool,
        "level": req.level,
        "summary": req.summary,
        "args": req.command,
        "reasons": req.risk.reasons if req.risk else [],
        "one_time": req.level in ("high", "critical") or req.risk_class == "send",
    })
    return answer_from(raw)


def answer_from(raw: Any) -> Answer:
    """Accepts "approved" / "rejected", or {"decision": ..., "args": {...}, "always": bool}."""
    if isinstance(raw, str):
        return Answer(raw)  # type: ignore[arg-type]
    if isinstance(raw, dict):
        decision = raw.get("decision", "rejected")
        if decision not in ("approved", "edited", "rejected"):
            decision = "rejected"
        return Answer(decision, always=bool(raw.get("always")), edited_command=raw.get("args"),
                      note=str(raw.get("note", "")))
    return Answer("rejected", note="unreadable answer")


def wrap_tool(tool: BaseTool, *, agent: str, container: str, risk_class: str, setting: str | None,
              ctx: RunContext, risk: RiskResult | None = None) -> BaseTool:
    gate = Gate(ctx.audit, _ask, setting=setting or "by_risk", allowed_always=ctx.allowed_always)
    key = f"{agent}.{container}"

    async def run(**kwargs: Any) -> Any:
        req = Request(tool=key, risk_class=risk_class, summary=f"{tool.name}({_short(kwargs)})",  # type: ignore[arg-type]
                      command=kwargs, run_id=ctx.run_id, container_id=agent, risk=risk)  # type: ignore[arg-type]
        try:
            args = gate.check(req)  # may pause here; nothing has happened yet
        except NotApproved:
            return f"The user rejected this call to {tool.name}. Do not try it again."
        return await tool.ainvoke(args if isinstance(args, dict) else kwargs)

    return StructuredTool.from_function(coroutine=run, name=tool.name, description=tool.description,
                                        args_schema=tool.args_schema)


def _short(kwargs: dict[str, Any]) -> str:
    text = ", ".join(f"{k}={v!r}" for k, v in kwargs.items())
    return text if len(text) <= 200 else text[:197] + "..."
