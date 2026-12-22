"""Talks to the long-lived PowerShell parser helper (ps_helper.ps1).

One helper process serves every check, so a check costs milliseconds, not a new
PowerShell start. If the helper is down, crashes or doesn't answer in time, the
caller gets HelperUnavailable, and the risk gate scores the command high.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
from importlib.resources import files
from typing import Any

DEFAULT_TIMEOUT = 10.0


class HelperUnavailable(Exception):
    """The helper is not running, crashed, or timed out."""


def find_powershell() -> str | None:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    builtin = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if os.path.exists(builtin):
        return builtin
    return shutil.which("powershell")


class PowerShellHelper:
    def __init__(self, timeout: float = DEFAULT_TIMEOUT, exe: str | None = None):
        self.timeout = timeout
        self.exe = exe or find_powershell()
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._next_id = 0

    # ------------------------------------------------------------ process

    def _start(self) -> None:
        if self.exe is None:
            raise HelperUnavailable("powershell.exe not found")
        script = str(files("citrusdesk.risk").joinpath("ps_helper.ps1"))
        # When started from PowerShell 7, PSModulePath points at PowerShell 7 modules,
        # which Windows PowerShell 5.1 can't load. Without it, 5.1 uses its own.
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        try:
            self._proc = subprocess.Popen(
                [self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as e:
            raise HelperUnavailable(f"could not start the PowerShell helper: {e}") from None
        self._lines = queue.Queue()
        self._stderr: list[str] = []
        threading.Thread(target=self._pump, args=(self._proc, self._lines), daemon=True).start()
        threading.Thread(target=self._pump_err, args=(self._proc, self._stderr), daemon=True).start()

    @staticmethod
    def _pump(proc: subprocess.Popen[str], lines: queue.Queue[str | None]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)  # the helper exited

    @staticmethod
    def _pump_err(proc: subprocess.Popen[str], keep: list[str]) -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            keep.append(line.rstrip())
            del keep[:-20]  # the last 20 lines are enough to explain a crash

    def _why(self) -> str:
        tail = " | ".join(x for x in getattr(self, "_stderr", []) if x)[-500:]
        return f": {tail}" if tail else ""

    def close(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except OSError:
                pass
            self._proc = None

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ------------------------------------------------------------ requests

    def request(self, op: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            if not self.alive():
                self._start()
            assert self._proc is not None and self._proc.stdin is not None
            self._next_id += 1
            rid = self._next_id
            try:
                self._proc.stdin.write(json.dumps({"id": rid, "op": op, **fields}) + "\n")
                self._proc.stdin.flush()
            except OSError as e:
                self.close()
                raise HelperUnavailable(f"helper pipe broke: {e}") from None
            while True:
                try:
                    line = self._lines.get(timeout=self.timeout)
                except queue.Empty:
                    self.close()  # a stuck helper is restarted on the next request
                    raise HelperUnavailable(f"helper did not answer within {self.timeout}s") from None
                if line is None:
                    why = self._why()
                    self.close()
                    raise HelperUnavailable("helper exited" + why)
                try:
                    reply = json.loads(line)
                except json.JSONDecodeError:
                    continue  # stray output; keep reading
                if reply.get("id") != rid:
                    continue  # a late answer to an earlier, timed-out request
                if "error" in reply:
                    raise HelperUnavailable(f"helper error: {reply['error']}")
                return reply["result"]

    def parse(self, command: str) -> dict[str, Any]:
        return self.request("parse", command=command)

    def signature(self, path: str) -> dict[str, Any]:
        return self.request("signature", path=path)


_shared: PowerShellHelper | None = None


def shared_helper() -> PowerShellHelper:
    """The one helper process used by the risk gate."""
    global _shared
    if _shared is None:
        _shared = PowerShellHelper()
    return _shared
