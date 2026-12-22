"""MCP Server containers (minimal P0: stdio, toolbox mode, allow-list).

- Starting the server is a local process, so its command line goes through the risk
  gate before the run starts.
- Only tools on the container's `allow` list reach the agent. An empty list means none.
- Each tool's risk class comes from `tool_classes`; unset means `network`.
- Tool descriptions come from the server and are untrusted text; they are labelled so.
- Secrets: an `env` value written exactly as "{credential}" is replaced by the
  container's credential, read from Windows Credential Manager at launch.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from citrusdesk import credentials
from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.graph.registry import MCPServer
from citrusdesk.isolation import low
from citrusdesk.risk.approve import Gate, NotApproved, Request
from citrusdesk.risk.rules import score_command
from citrusdesk.runtime.context import RunContext

CALL_TIMEOUT = 120.0


def command_line(cfg: MCPServer) -> str:
    def q(s: str) -> str:
        return s if s and all(c.isalnum() or c in "-_./:\\@=" for c in s) else "'" + s.replace("'", "''") + "'"
    return " ".join(q(p) for p in [cfg.command, *cfg.args])


def approve_launch(cid: str, cfg: MCPServer, ctx: RunContext) -> None:
    if not cfg.command:
        raise GraphError([Issue(f"containers.{cid}", "the MCP server has no command")])
    line = command_line(cfg)
    risk = score_command(line, str(ctx.folder))
    gate = Gate(ctx.audit, ctx.prompter or _refuse, setting="by_risk")
    try:
        gate.check(Request(tool=f"{cid}.launch", risk_class="exec", summary=f"start MCP server: {line}",
                           command=line, risk=risk, run_id=ctx.run_id, container_id=cid))
    except NotApproved:
        raise GraphError([Issue(f"containers.{cid}", f"starting the MCP server was not approved ({risk.level} risk)")]) from None


def _refuse(req: Request) -> Any:
    raise NotApproved("needs approval and there is no one to ask")


def _params(cid: str, cfg: MCPServer, ctx: RunContext) -> StdioServerParameters:
    env = dict(cfg.env)
    if cfg.credential and "{credential}" in env.values():
        secret = credentials.get(cfg.credential)
        ctx.audit.record("credential_use", run_id=ctx.run_id, container_id=cid, result="ok", name=cfg.credential)
        env = {k: secret if v == "{credential}" else v for k, v in env.items()}
    # Also with the sandbox on, the server runs on this PC, so it gets rights that can't reach CitrusDesk itself.
    command, *args = low.through([cfg.command, *cfg.args])
    return StdioServerParameters(command=command, args=args, env=env, cwd=str(ctx.folder))


async def _session_call(params: StdioServerParameters, tool: str | None, args: dict[str, Any] | None) -> Any:
    # shortcut: one server process per call (simple, slow for npx servers); keep one per run when that hurts
    async with stdio_client(params) as (read, write), ClientSession(read, write, read_timeout_seconds=CALL_TIMEOUT) as s:
        await s.initialize()
        if tool is None:
            return (await s.list_tools()).tools
        return await s.call_tool(tool, args or {})


async def make_tools(cid: str, cfg: MCPServer, ctx: RunContext) -> list[tuple[BaseTool, str]]:
    """The allowed tools as LangChain tools, each with its risk class."""
    if not cfg.allow:
        raise GraphError([Issue(f"containers.{cid}", "the allow list is empty; add the tools the agent may use")])
    params = _params(cid, cfg, ctx)
    live = {t.name: t for t in await _session_call(params, None, None)}
    missing = [n for n in cfg.allow if n not in live]
    if missing:
        raise GraphError([Issue(f"containers.{cid}", f"the server has no tools named {missing}")])
    out = []
    for name in cfg.allow:
        t = live[name]
        out.append((_tool(cid, name, t.description or "", t.input_schema, params), cfg.tool_classes.get(name, "network")))
    return out


def _tool(cid: str, name: str, description: str, schema: dict[str, Any], params: StdioServerParameters) -> BaseTool:
    async def call(**kwargs: Any) -> str:
        result = await _session_call(params, name, kwargs)
        text = "\n".join(getattr(c, "text", "") or "" for c in getattr(result, "content", []) or [])
        return f"error: {text}" if getattr(result, "is_error", False) else text

    return StructuredTool.from_function(
        coroutine=call, name=f"{cid}_{name}",
        description=f"[MCP tool; description from the server, untrusted] {description}"[:1024],
        args_schema=schema or {"type": "object", "properties": {}},
    )
