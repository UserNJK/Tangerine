"""Workspace rules checked before a run builds anything.

`roe-eval` workspaces run models that may try to cheat, so they start locked down:
- code runs only with `container` isolation (Docker), unless the person turned the sandbox off
  with the passkey
- no Python code (Python containers, Router/Loop code), HTTP or MCP servers, until the person
  turns each one on in the workspace's `enabled` list
Heretic (uncensored) model variants may run only in `roe-eval` workspaces, and
only with the sandbox on.
"""

from __future__ import annotations

from citrusdesk.graph import registry as reg
from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.runtime.context import RunContext

LOCKED = ("code.python", "api.http", "mcp.server")  # in roe-eval, off until enabled


def _is_heretic(model: str) -> bool:
    return "heretic" in model.lower()  # shortcut: by name; use a model list in settings once models are managed


def check(configs: dict[str, reg.ContainerType], ctx: RunContext) -> None:
    issues: list[Issue] = []
    roe_eval = ctx.purpose == "roe-eval"
    for cid, cfg in sorted(configs.items()):
        where = f"containers.{cid}"
        if roe_eval:
            needs = cfg.type_id if cfg.type_id in LOCKED else ("code.python" if cfg.code_refs() else None)
            if needs and needs not in ctx.enabled:
                issues.append(Issue(where, f"{needs} is off in roe-eval workspaces; turn it on in the workspace's "
                                           f"enabled list to use it"))
        if isinstance(cfg, reg.ChatLLM) and _is_heretic(cfg.model) and not roe_eval:
            issues.append(Issue(where, "Heretic model variants run only in roe-eval workspaces"))
        if isinstance(cfg, reg.ChatLLM) and _is_heretic(cfg.model) and roe_eval and ctx.isolation != "container":
            issues.append(Issue(where, "Heretic model variants need the sandbox on"))
    if roe_eval and ctx.isolation != "container" and not ctx.sandbox_unlocked:
        issues.append(Issue("workspace", "roe-eval workspaces need container isolation (Docker)"))
    if issues:
        ctx.audit.record("blocked", run_id=ctx.run_id, result="blocked", reason="workspace rules",
                         issues=[f"{i.where}: {i.message}" for i in issues])
        raise GraphError(issues)
