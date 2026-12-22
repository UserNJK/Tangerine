"""Append-only audit log.

One JSON line per event. Each line carries the hash of the line before it, so an
edited or deleted line breaks the chain and `verify` finds it. The log has no
method to change or remove a line, and nothing in CitrusDesk turns it off.

The rule that matters most: if the log can't be written, the action does not run.
Write the event first (`record` raises AuditError on any failure), then act.

Event types:
- risk_check      every command / code check: what, score, level, reasons
- approval        every approval decision: approved / edited / rejected, and the edit
- admin_action    every UAC action: before (result "requested") and after (exit code)
- send            every send, post or delete, with its target
- credential_use  every use of a credential, by name only
- pinned_output   every run that used a pinned or frozen output
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVENT_TYPES = frozenset({"risk_check", "approval", "admin_action", "send", "credential_use", "pinned_output",
                         "blocked", "sandbox_run"})
GENESIS = "0" * 16


class AuditError(Exception):
    """The audit log could not be written. The action must not run."""


def _line_hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()[:16]


class AuditLog:
    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._prev: str | None = None

    def _last_hash(self) -> str:
        if self._prev is not None:
            return self._prev
        try:
            with open(self.path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 65536))
                tail = f.read().decode("utf-8", errors="replace").rstrip("\n").split("\n")
            last = tail[-1] if tail and tail[-1] else ""
        except FileNotFoundError:
            last = ""
        except OSError as e:
            raise AuditError(f"can't read the audit log {self.path}: {e}") from None
        return _line_hash(last) if last else GENESIS

    def record(self, event: str, *, run_id: str | None = None, container_id: str | None = None,
               result: str, **fields: Any) -> dict[str, Any]:
        """Append one event. Raises AuditError if it can't be written durably."""
        if event not in EVENT_TYPES:
            raise AuditError(f"unknown audit event type {event!r}")
        if "value" in fields or "secret" in fields:
            raise AuditError("secrets are never written to the audit log")
        with self._lock:
            entry = {
                "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "event": event,
                "run_id": run_id,
                "container_id": container_id,
                "result": result,
                **fields,
                "prev": self._last_hash(),
            }
            try:
                line = json.dumps(entry, ensure_ascii=False, sort_keys=False, default=str)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                    f.write(line + "\n")
                    f.flush()
                    os.fsync(f.fileno())
            except (OSError, TypeError, ValueError) as e:
                self._prev = None  # re-read the file next time
                raise AuditError(f"can't write the audit log {self.path}: {e}") from None
            self._prev = _line_hash(line)
            return entry


def read(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def verify(path: str | os.PathLike[str]) -> list[str]:
    """Check the hash chain. Returns problems found; an empty list means intact."""
    problems = []
    prev = GENESIS
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                problems.append(f"line {n}: not valid JSON")
                prev = _line_hash(line)
                continue
            if entry.get("prev") != prev:
                problems.append(f"line {n}: chain broken (a line before it was changed, added or removed)")
            prev = _line_hash(line)
    return problems
