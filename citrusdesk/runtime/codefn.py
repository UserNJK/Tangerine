"""Load @g.code functions (Router conditions, Loop `until`) before a run starts.

The code is scanned first (citrusdesk.risk.codescan). Low-risk code may run; anything
higher needs a person's approval through the risk gate, and is refused when there is
no one to ask. The approval and the scan are written to the audit log.

The code is never loaded here: each call runs in a throwaway container, or with the sandbox off
in a Python of its own, and gets its value as plain data (a message arrives as its text).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.graph.schema import GraphDoc
from citrusdesk.risk.approve import Gate, NotApproved, Request
from citrusdesk.risk.codescan import scan_python
from citrusdesk.risk.rules import RiskResult
from citrusdesk.runtime.context import RunContext


def load_function(doc: GraphDoc, name: str, container: str, ctx: RunContext) -> Callable[[Any], Awaitable[Any]]:
    source = approved_source(doc, name, container, ctx)
    from citrusdesk.runtime.compiler import jsonable
    from citrusdesk.runtime.pyrun import run_code

    async def elsewhere(value: Any) -> Any:
        return await asyncio.to_thread(run_code, source, name, {}, str(ctx.folder), isolation=ctx.isolation, args=[jsonable(value)])
    return elsewhere


def approved_source(doc: GraphDoc, name: str, container: str, ctx: RunContext) -> str:
    """The code's source, once the risk gate has passed it. Raises GraphError if not."""
    source = doc.code.get(name)
    if source is None:
        raise GraphError([Issue(f"containers.{container}", f"code function {name!r} is missing")])
    scan = scan_python(source)
    risk = RiskResult(command=source, score=scan.score, level=scan.level, reasons=scan.reasons,
                      factors=scan.factors)
    req = Request(tool=f"{container}.code", risk_class="exec", summary=f"run code function {name}",
                  command=source, risk=risk, run_id=ctx.run_id, container_id=container)
    gate = Gate(ctx.audit, ctx.prompter or _refuse, setting="by_risk", ask_from="medium")
    try:
        approved = gate.check(req)
    except NotApproved:
        raise GraphError([Issue(f"containers.{container}", f"code {name!r} was not approved ({scan.level} risk)")]) from None
    if approved != source:
        raise GraphError([Issue(f"containers.{container}", "edit the code in the graph, not in the approval")])
    return source


def _refuse(req: Request) -> Any:
    raise NotApproved(f"{req.tool}: needs approval and there is no one to ask")
