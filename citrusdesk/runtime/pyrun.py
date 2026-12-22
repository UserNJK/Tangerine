"""Run a Python container's @g.code function: in the sandbox, or in a separate Python on this PC.

With the workspace's sandbox on (`container` isolation) the code runs in a throwaway
container (isolation/docker.py). If the sandbox is not ready the call fails; it never
falls back to this PC. With the sandbox off:

It runs in the workspace folder, as another program that can't reach CitrusDesk's own files (isolation/low.py).
After the time limit it is killed. That is NOT a sandbox: the code can read the person's other files and use the
internet (docs/ISOLATION.md). That's why the code goes through the risk gate first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

TIMEOUT = 60.0  # shortcut: fixed limit for every Python container; make it a setting when a graph needs more


class CodeTimeout(RuntimeError):
    """Not TimeoutError: that one means the whole run's time budget is used up."""


def run_code(source: str, name: str, kwargs: dict[str, Any], folder: str, timeout: float = TIMEOUT, *,
             isolation: str, args: list[Any] | None = None) -> Any:
    """Blocking. Raises CodeTimeout after `timeout`, or RuntimeError with the code's own error."""
    from citrusdesk.isolation import low, runner_for

    boxed = isolation == "container"
    if boxed:
        done = runner_for(isolation).run_code(source, name, args or [], kwargs, timeout)
    else:
        low.open_for(Path(folder))
        done = runner_for(isolation).run_code(source, name, args or [], kwargs, timeout, folder)
    if done.detail.startswith("stopped after"):
        raise CodeTimeout(f"code {name!r} ran longer than {timeout}s and was stopped")
    where = " in the sandbox" if boxed else ""
    if not done.ok or not isinstance(done.result, dict):
        raise RuntimeError(f"code {name!r} gave no result{where}: {done.detail}")
    if "error" in done.result:
        hint = ""
        if boxed and done.result["error"].startswith("FileNotFoundError"):
            hint = " (sandboxed code cannot see workspace files: send the text in with a Read file box)"
        raise RuntimeError(f"code {name!r} failed{where}: {done.result['error']}{hint}")
    return done.result.get("value")
