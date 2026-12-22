"""Tool risk classes, approval decisions and admin actions.

Rules this file keeps:
- Tool classes: read=low, write=medium, network=medium, send=always ask, exec=scored.
- The tools slot setting is never / by_risk / always.
- "Always allow" is only for low and medium. High and critical approvals are one-time.
- Every decision is written to the audit log before anything runs. No log, no action.
- CitrusDesk never runs as admin. An admin action runs only after an approval of that
  exact command, through UAC (Start-Process -Verb RunAs), and its exit code is logged.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from citrusdesk.risk.audit import AuditLog
from citrusdesk.risk.rules import LEVEL_ORDER, RiskResult

RiskClass = Literal["read", "write", "network", "send", "exec"]
ApprovalSetting = Literal["never", "by_risk", "always"]
Decision = Literal["approved", "edited", "rejected"]

CLASS_LEVEL: dict[str, str] = {"read": "low", "write": "medium", "network": "medium", "send": "high", "exec": "scored"}


class NotApproved(Exception):
    """The action was not approved, so it must not run."""


@dataclass
class Request:
    """One tool call or command waiting for a decision."""

    tool: str
    risk_class: RiskClass
    summary: str
    command: str | None = None
    risk: RiskResult | None = None  # set for exec
    run_id: str | None = None
    container_id: str | None = None
    target: str | None = None  # for send: where it goes

    @property
    def level(self) -> str:
        if self.risk_class == "exec":
            return self.risk.level if self.risk else "high"
        return CLASS_LEVEL[self.risk_class]


@dataclass
class Answer:
    decision: Decision
    always: bool = False  # "always allow this tool" (low/medium only)
    edited_command: str | None = None
    note: str = ""


Prompter = Callable[[Request], Answer]


@dataclass
class Gate:
    """Decides whether a request needs a person, asks, and logs the result."""

    audit: AuditLog
    prompter: Prompter
    setting: ApprovalSetting = "by_risk"
    ask_from: str = "medium"  # by_risk: ask at this level or above
    allowed_always: set[str] = field(default_factory=set)

    def needs_prompt(self, req: Request) -> bool:
        if req.risk_class == "send":
            return True  # send always asks, whatever the setting
        level = req.level
        if level in ("high", "critical"):
            return True  # high and critical always ask, even with "never"
        if self.setting == "always":
            return True
        if self.setting == "never":
            return False
        if req.tool in self.allowed_always:
            return False
        return LEVEL_ORDER.index(level) >= LEVEL_ORDER.index(self.ask_from)

    def check(self, req: Request) -> str | None:
        """Returns the command to run (maybe edited). Raises NotApproved or AuditError."""
        if req.risk is not None:
            self.audit.record("risk_check", run_id=req.run_id, container_id=req.container_id,
                              result=req.risk.level, tool=req.tool, **req.risk.as_dict())
        if not self.needs_prompt(req):
            self.audit.record("approval", run_id=req.run_id, container_id=req.container_id, result="approved",
                              tool=req.tool, level=req.level, by="setting", summary=req.summary)
            self._log_send(req)
            return req.command
        answer = self.prompter(req)
        always = answer.always and req.level in ("low", "medium") and req.risk_class != "send"
        self.audit.record("approval", run_id=req.run_id, container_id=req.container_id, result=answer.decision,
                          tool=req.tool, level=req.level, by="person", summary=req.summary,
                          command=req.command, edited_command=answer.edited_command,
                          always=always, note=answer.note)
        if answer.decision == "rejected":
            raise NotApproved(f"{req.tool}: rejected")
        if always:
            self.allowed_always.add(req.tool)
        self._log_send(req)
        if answer.decision == "edited":
            return answer.edited_command
        return req.command

    def _log_send(self, req: Request) -> None:
        if req.risk_class == "send":
            self.audit.record("send", run_id=req.run_id, container_id=req.container_id, result="approved",
                              tool=req.tool, target=req.target, summary=req.summary)


# ------------------------------------------------------------------ admin via UAC

Runner = Callable[[list[str]], int]


def _real_runner(argv: list[str]) -> int:  # pragma: no cover - shows a real UAC prompt
    return subprocess.run(argv, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def uac_argv(command: str) -> list[str]:
    """powershell -> Start-Process powershell -Verb RunAs -Wait, exit code passed back."""
    inner = f"& {{ {command} }}; exit $LASTEXITCODE"
    outer = (
        "$p = Start-Process -FilePath powershell.exe -Verb RunAs -Wait -PassThru "
        f"-ArgumentList @('-NoProfile','-NonInteractive','-Command',{_ps_quote(inner)}); exit $p.ExitCode"
    )
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", outer]


@dataclass
class Elevator:
    """Runs one approved command as admin. The approval is used up on use."""

    audit: AuditLog
    runner: Runner = _real_runner
    _approved: dict[str, int] = field(default_factory=dict)

    def approve(self, command: str, *, run_id: str | None = None, container_id: str | None = None) -> None:
        """Record that a person approved this exact command for one admin run."""
        self.audit.record("approval", run_id=run_id, container_id=container_id, result="approved",
                          tool="admin", level="critical", by="person", command=command, always=False)
        self._approved[command] = self._approved.get(command, 0) + 1

    def run(self, command: str, *, run_id: str | None = None, container_id: str | None = None) -> int:
        if self._approved.get(command, 0) < 1:
            raise NotApproved("admin actions need an approval of this exact command first")
        self._approved[command] -= 1
        self.audit.record("admin_action", run_id=run_id, container_id=container_id, result="requested",
                          command=command)
        code = self.runner(uac_argv(command))
        self.audit.record("admin_action", run_id=run_id, container_id=container_id,
                          result="ok" if code == 0 else "failed", command=command, exit_code=code)
        return code


def cli_prompter(req: Request) -> Answer:  # pragma: no cover - interactive
    """A plain console prompt, used by citrusdesk-cli until the app UI exists."""
    print(f"\n[{req.level.upper()}] {req.tool}: {req.summary}")
    if req.command:
        print(f"  command: {req.command}")
    if req.risk:
        for r in req.risk.reasons:
            print(f"  - {r}")
        print(f"  touches: {', '.join(req.risk.touches) or 'nothing found'}; can undo: {req.risk.can_undo}")
    one_time = req.level in ("high", "critical") or req.risk_class == "send"
    choices = "[y]es / [e]dit / [n]o" + ("" if one_time else " / [a]lways for this tool")
    while True:
        a = input(f"  {choices}? ").strip().lower()
        if a in ("y", "yes"):
            return Answer("approved")
        if a in ("n", "no", ""):
            return Answer("rejected")
        if a in ("e", "edit") and req.command is not None:
            return Answer("edited", edited_command=input("  new command: "))
        if a in ("a", "always") and not one_time:
            return Answer("approved", always=True)
