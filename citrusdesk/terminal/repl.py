"""The terminal screen of a terminal workspace: what the person sees and types."""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any

from citrusdesk import __version__, phases, skills
from citrusdesk.models import ollama
from citrusdesk.risk.approve import Answer, Request
from citrusdesk.risk.audit import AuditError, AuditLog
from citrusdesk.terminal.agent import MEMORY, Agent, Session
from citrusdesk.workspace import Workspace

COLORS = {"tool": "36", "result": "90", "warn": "33", "error": "31", "head": "1;33", "info": "90", "add": "32", "del": "31"}
HELP = f"""\
Type what you want, for example: "Find out why the tests fail and fix it".
It shows every change to a file and asks before it saves. Ctrl+C stops it.

/plan TASK        split a big task into phases, look at the plan, then do them one by one
/continue         go on with the phases that are not done
/redo N           do phase N again, and what depends on it
/skills [WORD]    list the skills; /skill NAME turns one on or off
/research TEXT    ask a research question, with sources
/paper TOPIC      start a paper; /paper list; /paper continue ID
/sandbox on|off   where commands run: in the sandbox on a copy, or on this PC after your yes
/sessions         earlier sessions; /resume N opens one
/compact          shorten the conversation    /clear  start a new one
/quit             close

Notes about the project that should always count go in {MEMORY} in the project folder."""


def clean(text: str) -> str:
    """Without control characters: text from a model or a file could use them to change what the screen shows."""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text.replace("\r\n", "\n"))
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)


class Console:
    def __init__(self) -> None:
        self.color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
        if self.color:
            os.system("")  # noqa: S605, S607 - switches on colors in the Windows console
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")

    def paint(self, text: str, kind: str) -> str:
        text = clean(text)
        return f"\x1b[{COLORS[kind]}m{text}\x1b[0m" if self.color and kind in COLORS else text

    def say(self, text: str, kind: str = "") -> None:
        if kind == "head":
            print()
        if kind == "tool":
            text = "• " + text.replace("\n", " ")[:200]
        if kind == "result":
            lines = text.strip().split("\n")
            text = "\n".join("  " + line for line in lines[:12]) + (f"\n  ... {len(lines) - 12} more lines" if len(lines) > 12 else "")
        print(self.paint(text, kind), flush=True)

    def stream(self, text: str) -> None:
        print(clean(text), end="", flush=True)

    def read(self, prompt: str) -> str:
        return input(self.paint(prompt, "head") if self.color else prompt)

    def show_diff(self, diff: str) -> None:
        for line in diff.split("\n"):
            kind = "add" if line.startswith("+") else "del" if line.startswith("-") else "info"
            print(self.paint(line, kind))

    def ask(self, request: Request, diff: str) -> Answer:
        """Nothing is cut here: a person must be able to see all of what they allow."""
        level = request.level
        print()
        if diff:
            self.show_diff(diff)
        self.say(f"[{level} risk] {request.summary}", "error" if level in ("high", "critical") else "warn")
        if request.command:
            print("  " + clean(request.command).replace("\n", "\n  "))
        for reason in request.risk.reasons if request.risk else []:
            self.say(f"  - {reason}", "warn")
        if request.risk and not request.risk.can_undo:
            self.say("  - This can't be undone.", "error")
        once = level in ("high", "critical") or bool(request.command)
        choices = "[y]es, [n]o" + (", [e]dit the command" if request.command else "") + ("" if once else ", [a]ll changes until you close this")
        while True:
            try:
                typed = self.read(f"Do it? {choices}: ").strip().lower()
            except EOFError:
                return Answer("rejected")
            if typed in ("y", "yes"):
                return Answer("approved")
            if typed in ("n", "no", ""):
                return Answer("rejected")
            if typed in ("a", "all") and not once:
                return Answer("approved", always=True)
            if typed in ("e", "edit") and request.command:
                changed = self.read("New command (empty: no): ").strip()
                return Answer("edited", edited_command=changed) if changed else Answer("rejected")


class Repl:
    def __init__(self, name: str, ws: Workspace, home: Path, console: Any = None, **kw: Any):
        self.name, self.ws, self.home, self.console = name, ws, home, console or Console()
        self.agent = Agent(ws.context(), ws.dir, home, self.console, **kw)

    def run(self) -> int:
        c = self.console
        c.say(f"Lemon · CitrusDesk {__version__}", "head")
        c.say(f"Project: {self.ws.folder}\n{self._sandbox_line()}\nType what you want, or /help.", "info")
        while True:
            try:
                line = c.read("\nlemon> ").strip()
            except EOFError:
                return 0
            except KeyboardInterrupt:
                c.say("\nType /quit to close.", "info")
                continue
            if line in ("/quit", "/exit"):
                return 0
            if line:
                self.handle(line)

    def handle(self, line: str) -> None:
        """One line from the person. A problem ends the line, not the program."""
        c = self.console
        try:
            if not line.startswith("/"):
                return self.agent.turn(line)
            word, _, rest = line[1:].partition(" ")
            command = getattr(self, f"do_{word.lower()}", None) if word.isalpha() else None
            if command is None:
                return c.say(f"There is no /{word}. Type /help for the list.", "warn")
            command(rest.strip())
        except KeyboardInterrupt:
            c.say("\nStopped.", "warn")
        except AuditError as e:
            c.say(f"The log can't be written, so nothing more was done: {e}", "error")
        except Exception as e:  # noqa: BLE001
            c.say(ollama.problem() or str(e) or type(e).__name__, "error")

    def _sandbox_line(self) -> str:
        return ("Sandbox on: commands run on a copy of the project, without internet." if self.ws.isolation == "container"
                else "Sandbox off: commands run on this PC, each after your yes.")

    # ---------------------------------------------------------------- commands

    def do_help(self, _: str) -> None:
        self.console.say(HELP)

    def do_plan(self, task: str) -> None:
        c = self.console
        if not task:
            return self._show_phases()
        change = ""
        while True:
            self.agent.plan(task, change)
            c.say("The plan", "head")
            for i, p in enumerate(self.agent.session.phases, 1):
                c.say(f"{i}. {p.title}\n   {self.agent.session.work[p.id]}")
            answer = c.read("\nStart? [y]es, [n]o, or type what to change: ").strip()
            if answer.lower() in ("y", "yes"):
                return self.do_continue("")
            if answer.lower() in ("n", "no", ""):
                return c.say("Nothing was started. /continue starts it later.", "info")
            change = answer

    def do_continue(self, _: str) -> None:
        if not any(p.status != "done" for p in self.agent.session.phases):
            return self.console.say("There is no open plan. /plan TASK makes one.", "warn")
        try:
            self.agent.work()
        finally:
            self._show_phases()

    def do_redo(self, number: str) -> None:
        s = self.agent.session
        if not number.isdigit() or not 1 <= int(number) <= len(s.phases):
            raise ValueError("Give the number of a phase, for example /redo 2.")
        phases.redo(s.phases, s.phases[int(number) - 1].id)
        self.do_continue("")

    def _show_phases(self) -> None:
        c = self.console
        if not self.agent.session.phases:
            return c.say("No plan yet. /plan TASK makes one.", "info")
        c.say(self.agent.session.task[:200], "head")
        for i, p in enumerate(self.agent.session.phases, 1):
            c.say(f" {'✓' if p.status == 'done' else '○'} {i}. {p.title}" + (f" ({p.status}{': ' + p.error if p.error else ''})"
                                                                              if p.status in ("failed", "stopped") else ""))

    def do_skills(self, word: str) -> None:
        on = self.agent.session.skills
        found = [s for s in skills.available(self.agent.ctx.folder, self.home) if word.lower() in f"{s.id} {s.description}".lower()]
        for s in sorted(found, key=lambda s: s.id not in on)[:20]:
            self.console.say(f"{'✓' if s.id in on else ' '} {s.id} ({s.where}): {s.description[:110]}")
        if len(found) > 20:
            self.console.say(f"... {len(found) - 20} more. /skills WORD searches.", "info")

    def do_skill(self, name: str) -> None:
        on = self.agent.session.skills
        if name in on:
            on.remove(name)
            return self.console.say(f"{name} is off.")
        if name not in {s.id for s in skills.available(self.agent.ctx.folder, self.home)}:
            raise ValueError(f"There is no skill {name!r}. /skills lists them.")
        on.append(name)
        self.console.say(f"{name} is on.")

    def do_sandbox(self, value: str) -> None:
        c, on = self.console, value == "on"
        if value not in ("on", "off"):
            return c.say(self._sandbox_line() + " Change it with /sandbox on or /sandbox off.")
        if not on:
            c.say("With the sandbox off, commands run on this PC. They can read your files and use the internet, but change files only in this project, "
                  "and they can't reach CitrusDesk itself. You see each command first.", "warn")
            if c.read("Turn it off? [y]es, [n]o: ").strip().lower() not in ("y", "yes"):
                return c.say("The sandbox stays on.")
            # written before the change: if the log can't be written, the sandbox stays on
            AuditLog(self.ws.audit_log).record("approval", result="approved", by="person", prompt="turn the sandbox off", passkey=False)
        self.ws.isolation = self.agent.ctx.isolation = "container" if on else "folder"
        self.ws.save(self.ws.dir)
        c.say(self._sandbox_line())

    def do_sessions(self, _: str) -> None:
        for i, s in enumerate(self.agent.sessions()[:15], 1):
            left = sum(p["status"] != "done" for p in s["phases"])
            self.console.say(f"{i}. {time.strftime('%d %b %H:%M', time.localtime(s['updated']))}  {s['title']}"
                             + (f"  ({left} phases open)" if left else ""))

    def do_resume(self, number: str) -> None:
        rows = self.agent.sessions()
        n = int(number) if number.isdigit() else 1
        if not 1 <= n <= len(rows):
            raise ValueError("There is no such session. /sessions lists them.")
        self.agent.resume(rows[n - 1]["id"])
        self.console.say(f"Back in: {self.agent.session.title}")
        if self.agent.session.phases:
            self._show_phases()

    def do_compact(self, _: str) -> None:
        self.agent.compact()
        self.agent.save()

    def do_clear(self, _: str) -> None:
        self.agent.clear()
        self.console.say("New conversation. The old one is in /sessions.")

    def do_research(self, question: str) -> None:
        import httpx

        from citrusdesk.research.engine import Research
        from citrusdesk.research.report import Report, markdown
        from citrusdesk.research.sources import Searcher

        if not question:
            raise ValueError("Type a question after /research.")
        report = Report(title=question[:120], mode="quick")

        def show(event: dict[str, Any]) -> None:
            if event["type"] == "stage":
                self.console.say(event["detail"], "tool")

        async def work() -> None:
            async with httpx.AsyncClient(timeout=30) as client:
                await Research(self.agent.ctx.folder, report, show, Searcher(client)).turn(question)

        asyncio.run(work())
        self.console.say("\n" + markdown(report))

    def do_paper(self, rest: str) -> None:
        from citrusdesk.cli import main

        words = shlex.split(rest, posix=False)
        if words[:1] == ["list"]:
            main(["paper", "list", self.name, "--home", str(self.home)])
        elif words[:1] == ["continue"] and len(words) > 1:
            main(["paper", "continue", self.name, *words[1:], "--home", str(self.home)])
        elif rest:
            chosen = [word for s in self.agent.session.skills for word in ("--skill", s)]
            main(["paper", "new", self.name, "--home", str(self.home), *chosen, "--", rest])
        else:
            raise ValueError("Type a topic after /paper, or /paper list, or /paper continue ID.")


__all__ = ["Console", "Repl", "Session", "clean"]
