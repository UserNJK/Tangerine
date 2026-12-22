"""A big task as a list of phases. Each one is saved when it ends, so work can stop, go on
later, or do one phase again. Used by the paper writer; the terminal agent will use it too.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel


class Phase(BaseModel):
    id: str
    title: str
    needs: list[str] = []  # phases whose result this one uses
    pause: bool = False  # stop after it, so the person can look before the rest is done
    status: Literal["waiting", "running", "done", "stopped", "failed"] = "waiting"
    error: str = ""


async def run(phases: list[Phase], do: Callable[[Phase], Awaitable[None]], changed: Callable[[], None]) -> bool:
    """Does every phase that is not done, in order. False if it paused before the end. `do` may add phases."""
    while phase := next((p for p in phases if p.status != "done"), None):
        phase.status, phase.error = "running", ""
        changed()
        try:
            await do(phase)
        except asyncio.CancelledError:
            phase.status = "stopped"
            changed()
            raise
        except Exception as e:
            phase.status, phase.error = "failed", str(e) or type(e).__name__
            changed()
            raise
        phase.status = "done"
        changed()
        if phase.pause:
            return not any(p.status != "done" for p in phases)
    return True


def redo(phases: list[Phase], phase_id: str) -> None:
    """Marks a phase, and every phase that uses its result, to be done again."""
    if phase_id not in {p.id for p in phases}:
        raise ValueError(f"there is no phase {phase_id!r}")
    again = {phase_id}
    while more := {p.id for p in phases if again & set(p.needs)} - again:
        again |= more
    for p in phases:
        if p.id in again:
            p.status, p.error = "waiting", ""
