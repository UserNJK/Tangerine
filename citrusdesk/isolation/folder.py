"""`folder` isolation: a separate Python on this PC. NOT a sandbox: the code can read the person's files.

It is another program with a low trust level (low.py), so it can't reach CitrusDesk itself.
"""

from __future__ import annotations

from pathlib import Path

from citrusdesk.isolation import low
from citrusdesk.isolation.base import MARK, Runner, RunResult


class FolderRunner(Runner):
    name = "folder"

    def _run(self, workdir: Path, command: str, timeout: float) -> RunResult:
        code, raw = low.run([low.python(), "-B", "-X", "utf8", *command.split()], workdir, timeout)
        out = raw.decode("utf-8", "replace")
        if code is None and MARK not in out:
            return RunResult(False, None, f"stopped after {timeout}s")
        return self.result(out, code or 0, out)
