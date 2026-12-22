"""The desktop app (`CitrusDesk.exe`): a pywebview window with the React UI.

- No server and no port: the built UI is inlined into one HTML string.
- Strict Content-Security-Policy: only the inlined script and style (by hash) may run.
- The page talks to Python only through `Api` below; every method checks its input,
  because the page is not trusted more than the model.
- Links to outside sites open in the normal browser. DevTools only in a dev run.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import threading
import uuid
import webbrowser
from collections.abc import Callable
from dataclasses import asdict
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

import webview
from pydantic import BaseModel, ConfigDict, Field, ValidationError, validate_call

from citrusdesk import __version__, credentials, passkey, workspace
from citrusdesk.graph import registry as reg
from citrusdesk.graph.errors import GraphError
from citrusdesk.graph.schema import dump_json
from citrusdesk.graph.validate import load, load_json, validate
from citrusdesk.risk.approve import Answer, Request
from citrusdesk.risk.audit import AuditLog
from citrusdesk.templates import TEMPLATES, Starter, fill

STRICT = ConfigDict(strict=True, extra="forbid")
PROMPT_TIMEOUT = 600  # seconds a pre-run approval waits; then it counts as rejected


# ------------------------------------------------------------------ page


def _sha(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


def page_html() -> str:
    """index.html with its JS and CSS inlined, and a CSP that allows only those two."""
    root = files("citrusdesk.app").joinpath("ui")
    html = root.joinpath("index.html").read_text(encoding="utf-8")
    scripts: list[str] = []
    styles: list[str] = []

    def script(m: re.Match[str]) -> str:
        js = root.joinpath(m[1].removeprefix("./")).read_text(encoding="utf-8")
        if "</script" in js.lower():
            raise ValueError("the UI bundle contains '</script' and can't be inlined")
        scripts.append(js)
        return f'<script type="module">{js}</script>'

    def style(m: re.Match[str]) -> str:
        css = root.joinpath(m[1].removeprefix("./")).read_text(encoding="utf-8")
        styles.append(css)
        return f"<style>{css}</style>"

    html = re.sub(r'<script type="module" crossorigin src="([^"]+)"></script>', script, html)
    html = re.sub(r'<link rel="stylesheet" crossorigin href="([^"]+)">', style, html)
    if len(scripts) != 1:
        raise ValueError(f"expected one script in the UI build, found {len(scripts)}")
    csp = ("default-src 'none'; "
           f"script-src {' '.join(map(_sha, scripts))}; "
           f"style-src {' '.join(map(_sha, styles)) or chr(39) + 'none' + chr(39)}; "
           "img-src data:; base-uri 'none'; form-action 'none'")
    meta = f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
    return html.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n' + meta, 1)


# ------------------------------------------------------------------ bridge inputs


class AnswerIn(BaseModel):
    model_config = STRICT
    decision: Literal["approved", "rejected"]
    always: bool = False


class SettingsIn(BaseModel):
    """Workspace settings the page may set. Workspace itself checks the combination
    (roe-eval needs container isolation)."""

    model_config = STRICT
    purpose: Literal["general", "research", "roe-eval", "terminal"] = "general"
    isolation: Literal["folder", "container"] = "folder"
    time_budget: float | None = Field(None, gt=0, le=7 * 24 * 3600)
    enabled: list[Literal["code.python", "api.http", "mcp.server"]] = []


WorkspaceName = str  # checked by workspace.workspace_dir (letters, digits, - and _)
Message = Field(max_length=100_000)


class Api:
    """Methods the page may call as `window.pywebview.api.<name>()`.

    Names follow Agent Protocol shapes loosely (runs, threads). Public methods only;
    anything starting with "_" is not reachable from the page.
    """

    def __init__(self, home: Path, push: Any = None):
        self._window = None
        self._home = home
        self._push = push or (lambda msg: None)
        self._lock = threading.RLock()
        self._runs: dict[str, dict[str, Any]] = {}
        self._prompts: dict[str, tuple[threading.Event, list[str]]] = {}
        self._picked = ""  # the project folder that the person chose last

    @validate_call(config=STRICT)
    def version(self) -> str:
        return __version__

    @validate_call(config=STRICT)
    def list_workspaces(self) -> dict[str, Any]:
        root = self._home / workspace.ROOT
        names = sorted(p.name for p in root.iterdir() if (p / "workspace.json").exists()) if root.exists() else []
        return {"home": str(self._home), "names": names}

    @validate_call(config=STRICT)
    def readiness(self, service: Literal["Ollama", "Sandbox"]) -> str:
        if service == "Sandbox":
            from citrusdesk.isolation import docker_ready

            return docker_ready() or "Ready"
        from citrusdesk.models.ollama import problem

        return problem() or "Ready"

    @validate_call(config=STRICT)
    def unsaved(self, dirty: bool) -> None:
        if self._window is not None:
            self._window.confirm_close = dirty

    @validate_call(config=STRICT)
    def history(self, name: WorkspaceName, run: str | None = None) -> list[dict[str, Any]]:
        root = workspace.load(name, self._home).dir.resolve()
        path = (root / "run_log.jsonl").resolve()
        if path.parent != root:
            raise ValueError("Run log must stay inside the workspace")
        if not path.is_file():
            return []
        index: dict[str, dict[str, Any]] = {}
        events = []
        current = None
        with path.open(encoding="utf-8") as log:
            for line in log:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue  # incomplete final write
                if not isinstance(event, dict):
                    continue
                # Older logs only tag the start and resume events.
                current = event.get("run_id", current)
                if not isinstance(current, str):
                    continue
                if run is not None:
                    if current == run:
                        events.append(event)
                elif event.get("mode") == "run":
                    item = index.setdefault(current, {"id": current, "start": event["time"]})
                    item.update(status=event["status"], error=event.get("error"))
        return events if run is not None else list(reversed(index.values()))

    @validate_call(config=STRICT)
    def metrics(self, name: WorkspaceName, run: str) -> list[dict[str, Any]]:
        import sqlite3
        from contextlib import closing

        root = Path(workspace.load(name, self._home).folder).resolve()
        path = (root / "roe_metrics.sqlite").resolve()
        if path.parent != root:
            raise ValueError("Metrics must stay inside the workspace")
        if not path.is_file():
            return []
        rows: dict[float, dict[str, Any]] = {}
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("pragma trusted_schema=off")
            for stamp, key, value in db.execute(
                "select time, key, value from metrics where run_id=? order by rowid", (run,)
            ):
                if key in ("step", "reward", "pass_rate", "hidden_pass_rate") or key.startswith("exploit_"):
                    number = json.loads(value)
                    if type(number) in (int, float):
                        rows.setdefault(stamp, {})[key] = number
        return [row for row in rows.values() if "hidden_pass_rate" in row]

    @validate_call(config=STRICT)
    def overview(self, name: WorkspaceName) -> dict[str, Any]:
        ws = workspace.load(name, self._home)
        log = ws.dir / "run_log.jsonl"
        last = log.stat().st_mtime if log.is_file() and not log.is_symlink() else None
        return {"purpose": ws.purpose, "isolation": ws.isolation, "last": last, "folder": ws.folder}

    @validate_call(config=STRICT)
    def templates(self) -> list[dict[str, Any]]:
        """The citrus starting points, for the start screen."""
        return [asdict(t) for t in TEMPLATES]

    @validate_call(config=STRICT)
    def create_workspace(self, name: WorkspaceName, settings: SettingsIn,
                         starter: Starter = "empty", folder: str = "") -> dict[str, Any]:
        """A new workspace. Its runs may use only `<home>/<name>`, or the project folder that the person picked."""
        if folder and folder != self._picked:  # the page can't choose a folder by itself
            raise ValueError("Choose the project folder again.")
        try:
            ws = workspace.create(name, Path(folder or self._home / name), self._home, **settings.model_dump())
        except ValidationError as e:
            raise ValueError("; ".join(x["msg"] for x in e.errors())) from None
        except FileExistsError:
            raise ValueError(f"a workspace named {name!r} already exists") from None
        fill(ws, starter)
        return self.workspace_settings(name)

    @validate_call(config=STRICT)
    def pick_folder(self) -> str:
        """Asks for a project folder with the Windows dialog. "" if the person cancels."""
        found = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if found:
            workspace.check_project(Path(found[0]), self._home)
            self._picked = found[0]
        return found[0] if found else ""

    @validate_call(config=STRICT)
    def open_terminal(self, name: WorkspaceName) -> None:
        """Opens the coding agent of a terminal workspace in a console window of its own."""
        if workspace.load(name, self._home).purpose != "terminal":
            raise ValueError("this is not a terminal workspace")
        program = ([str(Path(sys.executable).with_name("citrusdesk-cli.exe"))] if getattr(sys, "frozen", False)
                   else [sys.executable, "-P", "-c", "import sys; from citrusdesk.cli import main; sys.exit(main())"])
        # started in the home folder: from a project folder, Windows would look for programs there first
        subprocess.Popen([*program, "terminal", name, "--home", str(self._home)], cwd=self._home,
                         creationflags=subprocess.CREATE_NEW_CONSOLE)

    @validate_call(config=STRICT)
    def workspace_settings(self, name: WorkspaceName) -> dict[str, Any]:
        ws = workspace.load(name, self._home)
        sandbox = None
        if ws.isolation == "container":
            from citrusdesk.isolation import docker_ready

            sandbox = docker_ready() or "ready"
        return {"name": name, "folder": ws.folder, "purpose": ws.purpose, "isolation": ws.isolation,
                "time_budget": ws.time_budget, "enabled": list(ws.enabled), "sandbox": sandbox}

    @validate_call(config=STRICT)
    def update_workspace_settings(self, name: WorkspaceName, settings: SettingsIn) -> dict[str, Any]:
        """Changes purpose, isolation, time budget and enabled boxes. The folder stays."""
        ws = workspace.load(name, self._home)
        if (settings.purpose == "terminal") != (ws.purpose == "terminal"):
            raise ValueError("A terminal workspace stays one, and another one can't become one. Make a new workspace instead.")
        # An unlocked safety experiment stays unlocked only while it is one with the sandbox off.
        still = ws.sandbox_unlocked and settings.purpose == "roe-eval" and settings.isolation == "folder"
        self._save_settings(ws, **settings.model_dump(), sandbox_unlocked=still)
        return self.workspace_settings(name)

    @validate_call(config=STRICT)
    def passkey_set(self) -> bool:
        return passkey.is_set()

    @validate_call(config=STRICT)
    def create_passkey(self, text: str) -> None:
        """Only the first one: it can't be replaced from the page."""
        passkey.create(text)

    @validate_call(config=STRICT)
    def set_sandbox(self, name: WorkspaceName, on: bool, key: str = "") -> dict[str, Any]:
        """The Sandbox switch. Turning it off in a safety experiment needs the passkey."""
        ws = workspace.load(name, self._home)
        if any(r["ws"].dir == ws.dir for r in self._runs.values()):
            raise ValueError("wait for the run to finish, or stop it first")
        locked = ws.purpose == "roe-eval"
        if not on:
            allowed = not locked or passkey.check(key)
            # Written before the change: if the log can't be written, the sandbox stays on.
            AuditLog(ws.audit_log).record("approval", result="approved" if allowed else "rejected", by="person",
                                          prompt="turn the sandbox off", passkey=locked)
            if not allowed:
                time.sleep(1)  # slows down guessing
                raise ValueError("Wrong passkey. The sandbox is still on.")
        self._save_settings(ws, isolation="container" if on else "folder", sandbox_unlocked=locked and not on)
        return self.workspace_settings(name)

    def _save_settings(self, ws: workspace.Workspace, **changes: Any) -> None:
        try:
            new = workspace.Workspace(**{**ws.model_dump(), **changes})
        except ValidationError as e:
            raise ValueError("; ".join(x["msg"] for x in e.errors())) from None
        new.save(ws.dir)
    @validate_call(config=STRICT)
    def get_graph(self, name: WorkspaceName) -> dict[str, Any]:
        ws = workspace.load(name, self._home)
        return json.loads(ws.graph_path.read_text(encoding="utf-8"))

    @validate_call(config=STRICT)
    def catalog(self) -> dict[str, Any]:
        """Every container type, for the canvas palette and side panel."""
        return {
            "types": {tid: {**info, "doc": (reg.BY_TYPE_ID[tid].__doc__ or "").strip()}
                      for tid, info in reg.json_schema().items()},
            "casts": [list(c) for c in reg.IMPLICIT_CASTS],
        }

    @validate_call(config=STRICT)
    def ports(self, type_id: str, config: dict[str, Any]) -> list[dict[str, Any]]:
        """The ports a container has with this config (Python inputs, Router branches, ...)."""
        try:
            box = reg.get_type(type_id).model_validate(config)
        except ValidationError as e:
            raise ValueError("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())) from None
        return [{"name": p.name, "kind": p.kind, "direction": p.direction, "dtype": p.dtype, "many": p.many}
                for p in box.ports()]

    @validate_call(config=STRICT)
    def save_graph(self, name: WorkspaceName, doc: dict[str, Any]) -> dict[str, Any]:
        """Checks the canvas's graph and writes it. Nothing is written if it is not valid."""
        ws = workspace.load(name, self._home)
        try:
            checked = load(doc)
        except GraphError as e:
            return {"ok": False, "issues": [str(i) for i in e.issues]}
        ws.graph_path.write_text(dump_json(checked), encoding="utf-8")
        try:
            validate(checked, runnable=True)
            not_ready: list[str] = []
        except GraphError as e:
            not_ready = [str(i) for i in e.issues]
        return {"ok": True, "not_ready": not_ready, "missing_credentials": credentials.missing(checked)}

    @validate_call(config=STRICT)
    def start_run(self, name: WorkspaceName, text: str = Message) -> str:
        ws = workspace.load(name, self._home)
        run = uuid.uuid4().hex[:12]
        doc = load_json(ws.graph_path.read_text(encoding="utf-8"))
        if not text.strip() and any(c.type == "io.chat_input" for c in doc.containers):
            raise ValueError("Enter a message for Chat Input.")
        with self._lock:
            if self._runs:
                raise ValueError("Stop the current run first.")
            self._runs[run] = {"ws": ws, "thread_id": None, "doc": doc, "stop": threading.Event()}
        threading.Thread(target=self._run, args=(run, text, None), daemon=True).start()
        return run

    @validate_call(config=STRICT)
    def resume_run(self, run: str, answers: dict[str, AnswerIn]) -> None:
        with self._lock:
            info = self._runs.get(run)
            if not info or not info.pop("paused", False):
                raise ValueError("no paused run with that id")
        resume = {k: a.model_dump() for k, a in answers.items()}
        threading.Thread(target=self._run, args=(run, None, resume), daemon=True).start()

    @validate_call(config=STRICT)
    def stop_run(self, run: str) -> None:
        with self._lock:
            info = self._runs.get(run)
            if not info:
                raise ValueError("No active run with this id.")
            if info["stop"].is_set():
                return
            info["stop"].set()
            if info.get("paused"):
                self._stopped(run)
                return
            if task := info.get("task"):
                try:
                    task.get_loop().call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    pass  # worker is closing its loop

    # -------------------------------------------------------------- research (docs/RESEARCH_API.md)

    def _research_folder(self, name: str) -> Path:
        ws = workspace.load(name, self._home)
        if ws.purpose != "research":
            raise ValueError("this is not a research workspace")
        return Path(ws.folder)

    @validate_call(config=STRICT)
    def research_services(self) -> list[dict[str, str]]:
        from citrusdesk.research import web
        from citrusdesk.research.sources import LABELS

        ollama, search = self.readiness("Ollama"), web.problem()
        state = {"ollama": ("error", ollama) if ollama != "Ready" else ("ready", ""),
                 "web": ("off", search) if search else ("ready", ""),
                 "library": ("ready", "Put PDFs, Markdown or text files in the library folder.")}
        return [{"id": k, "label": v, "state": state.get(k, ("ready", ""))[0], "hint": state.get(k, ("ready", ""))[1]}
                for k, v in {"ollama": "Ollama", **LABELS}.items()]

    @validate_call(config=STRICT)
    def research_library(self, name: WorkspaceName, show: bool = False) -> list[str]:
        """The files in the workspace's library folder. `show` also opens the folder in Explorer."""
        from citrusdesk.research import library

        folder = self._research_folder(name) / "library"
        if show:
            folder.mkdir(exist_ok=True)
            os.startfile(folder)
        return [p.relative_to(folder).as_posix() for p in library.files(folder.parent)]

    @validate_call(config=STRICT)
    def research_reports(self, name: WorkspaceName) -> list[dict[str, Any]]:
        from citrusdesk.research import report

        return report.listing(self._research_folder(name))

    @validate_call(config=STRICT)
    def research_report(self, name: WorkspaceName, report_id: str) -> dict[str, Any]:
        from citrusdesk.research import report

        return report.load(self._research_folder(name), report_id).model_dump()

    @validate_call(config=STRICT)
    def research_export(self, name: WorkspaceName, report_id: str, format: Literal["markdown", "bibtex"]) -> str:
        from citrusdesk.research import report

        write = {"markdown": report.markdown, "bibtex": report.bibtex}[format]
        return write(report.load(self._research_folder(name), report_id))

    @validate_call(config=STRICT)
    def research_start(self, name: WorkspaceName, question: str = Field(max_length=4000),
                       mode: Literal["quick", "deep", "review"] = "quick", report_id: str = "") -> str:
        from citrusdesk.research.report import Report
        from citrusdesk.research.report import load as load_report

        folder = self._research_folder(name)
        question = question.strip()
        if not question:
            raise ValueError("Type a question first.")
        run = uuid.uuid4().hex[:12]
        with self._lock:
            if self._runs:
                raise ValueError("Stop the current run first.")
            report = load_report(folder, report_id) if report_id else Report(title=question[:120], mode=mode)
            report.mode = mode
            self._runs[run] = {"ws": workspace.load(name, self._home), "stop": threading.Event()}

        def work(emit: Callable[[dict[str, Any]], None], searcher: Any) -> Any:
            from citrusdesk.research.engine import Research

            return Research(folder, report, emit, searcher).turn(question)

        threading.Thread(target=self._work, args=(run, "research", work), daemon=True).start()
        return run

    # -------------------------------------------------------------- papers (docs/PAPERS.md)

    @validate_call(config=STRICT)
    def paper_choices(self, name: WorkspaceName) -> dict[str, Any]:
        from citrusdesk import skills
        from citrusdesk.research.latex import STYLES

        found = skills.available(self._research_folder(name), self._home)
        return {"styles": {k: s.label for k, s in STYLES.items()}, "skills": [s.model_dump(exclude={"text"}) for s in found]}

    @validate_call(config=STRICT)
    def skills_folder(self, name: WorkspaceName) -> None:
        """Opens this workspace's skills folder in Explorer. One folder with a SKILL.md is one skill."""
        folder = self._research_folder(name) / "skills"
        folder.mkdir(exist_ok=True)
        os.startfile(folder)

    @validate_call(config=STRICT)
    def papers(self, name: WorkspaceName) -> list[dict[str, Any]]:
        from citrusdesk.research import paper

        return paper.listing(self._research_folder(name))

    @validate_call(config=STRICT)
    def paper(self, name: WorkspaceName, paper_id: str) -> dict[str, Any]:
        from citrusdesk.research import paper

        return paper.load(self._research_folder(name), paper_id).model_dump()

    @validate_call(config=STRICT)
    def paper_start(self, name: WorkspaceName, settings: dict[str, Any]) -> str:
        """Makes a paper and writes its outline. `settings`: topic, notes, shape, style, authors, skills."""
        from citrusdesk.research.paper import Paper, change

        folder, topic = self._research_folder(name), str(settings.get("topic", "")).strip()
        if not topic:
            raise ValueError("Type a topic first.")
        new = Paper(title=topic[:120], topic=topic[:4000], shape=settings.get("shape", "study"))
        change(new, settings)
        return self._paper_run(name, folder, new)

    @validate_call(config=STRICT)
    def paper_run(self, name: WorkspaceName, paper_id: str, again: str = "") -> str:
        """Goes on with the phases that are not done. `again`: a phase to do again first."""
        from citrusdesk import phases
        from citrusdesk.research import paper

        folder = self._research_folder(name)
        found = paper.load(folder, paper_id)
        if again:
            phases.redo(found.phases, again)
        return self._paper_run(name, folder, found)

    @validate_call(config=STRICT)
    def paper_edit(self, name: WorkspaceName, paper_id: str, what: Literal["outline", "section", "settings"],
                   value: dict[str, Any]) -> dict[str, Any]:
        """The person's own changes. outline: title, sections. section: id, text. settings: notes, style, authors, skills."""
        from citrusdesk import store
        from citrusdesk.research import paper

        folder = self._research_folder(name)
        with self._lock:
            if self._runs:
                raise ValueError("Stop the current run first.")
            found = paper.load(folder, paper_id)
            if what == "outline":
                paper.edit_outline(found, value["title"], [paper.Section.model_validate(s) for s in value["sections"]])
            elif what == "section":
                paper.edit_section(found, value["id"], value["text"])
            else:
                paper.change(found, value)
            found.status = "waiting"
            store.save(folder, "papers", found)
        return found.model_dump()

    @validate_call(config=STRICT)
    def paper_text(self, name: WorkspaceName, paper_id: str, section_id: str) -> str:
        """One section as text to edit, with [n] for its sources."""
        from citrusdesk.research import paper

        found = paper.load(self._research_folder(name), paper_id)
        return next((paper.section_text(s) for s in found.sections if s.id == section_id), "")

    @validate_call(config=STRICT)
    def paper_open(self, name: WorkspaceName, paper_id: str, what: Literal["folder", "pdf"]) -> None:
        from citrusdesk.research import paper

        folder = self._research_folder(name)
        path = paper.files_folder(folder, paper.load(folder, paper_id))
        path = path / "paper.pdf" if what == "pdf" else path
        if not path.exists():
            raise ValueError("The files are not made yet.")
        os.startfile(path)

    def _paper_run(self, name: str, folder: Path, item: Any) -> str:
        run = uuid.uuid4().hex[:12]
        with self._lock:
            if self._runs:
                raise ValueError("Stop the current run first.")
            self._runs[run] = {"ws": workspace.load(name, self._home), "stop": threading.Event()}

        def work(emit: Callable[[dict[str, Any]], None], searcher: Any) -> Any:
            from citrusdesk.research.paper import Writer

            return Writer(folder, item, emit, searcher, home=self._home).run()

        threading.Thread(target=self._work, args=(run, "paper", work), daemon=True).start()
        return run

    @validate_call(config=STRICT)
    def answer_prompt(self, prompt_id: str, decision: Literal["approved", "rejected"]) -> None:
        waiting = self._prompts.get(prompt_id)
        if waiting is None:
            raise ValueError("no question with that id is waiting")
        waiting[1].append(decision)
        waiting[0].set()

    @validate_call(config=STRICT)
    def open_external(self, url: str) -> None:
        """Opens a web page in the normal browser, never inside the app."""
        if not re.match(r"^https?://", url, re.I):
            raise ValueError("only http and https links can be opened")
        webbrowser.open(url)

    # -------------------------------------------------------------- not reachable from the page

    def _ask(self, req: Request, stop: threading.Event | None = None) -> Answer:
        """Approvals needed before a run starts (code, MCP launch). Blocks that run's thread."""
        pid = uuid.uuid4().hex[:12]
        event, box = threading.Event(), []
        self._prompts[pid] = (event, box)
        risk = req.risk
        self._push({"kind": "prompt", "id": pid, "request": {
            "summary": req.summary, "command": req.command, "level": req.level,
            "reasons": risk.reasons if risk else [], "one_time": True}})
        try:
            deadline = time.monotonic() + PROMPT_TIMEOUT
            while not event.wait(.1):
                if (stop and stop.is_set()) or time.monotonic() >= deadline:
                    break
        finally:
            self._prompts.pop(pid, None)
        if stop and stop.is_set():
            return Answer("rejected")
        return Answer(box[0] if box else "rejected")  # type: ignore[arg-type]

    def _stopped(self, run: str) -> None:
        info = self._runs.pop(run)
        if "doc" in info:  # a graph run; research keeps its own reports
            event = {"mode": "run", "run_id": run, "time": time.time(), "status": "stopped"}
            with (info["ws"].dir / "run_log.jsonl").open("a", encoding="utf-8") as log:
                print(json.dumps(event), file=log)
        self._push({"kind": "finished", "run": run, "status": "stopped"})

    def _work(self, run: str, kind: str, work: Callable[[Callable[[dict[str, Any]], None], Any], Any]) -> None:
        """Runs one research question or paper to its end, in its own thread."""
        import httpx

        from citrusdesk.research.sources import Searcher

        info = self._runs[run]

        async def execute() -> None:
            info["task"] = asyncio.current_task()
            if info["stop"].is_set():
                raise asyncio.CancelledError
            async with asyncio.timeout(info["ws"].time_budget), httpx.AsyncClient(timeout=30) as client:
                await work(lambda ev: self._push({"kind": kind, "run": run, "event": ev}), Searcher(client))

        message: dict[str, Any] = {"status": "done", "error": None}
        try:
            asyncio.run(execute())
        except TimeoutError:
            message = {"status": "failed", "error": "The time limit in Settings was reached."}
        except (Exception, asyncio.CancelledError) as e:
            message = {"status": "failed", "error": str(e) or type(e).__name__}
            if not info["stop"].is_set() and (ollama := self.readiness("Ollama")) != "Ready":
                message["error"] = ollama
        with self._lock:
            if info["stop"].is_set():
                self._stopped(run)
            else:
                self._runs.pop(run)
                self._push({"kind": "finished", "run": run, **message})

    def _run(self, run: str, text: str | None, resume: Any) -> None:
        from citrusdesk.isolation.docker import stop_signal
        from citrusdesk.runtime.run import run_graph

        info = self._runs[run]
        ws, stop = info["ws"], info["stop"]

        async def execute():
            stop_signal.set(stop)
            info["task"] = asyncio.current_task()
            if stop.is_set():
                raise asyncio.CancelledError
            if "ctx" not in info:
                info["ctx"] = ws.context(prompter=lambda req: self._ask(req, stop), run_id=run)
            return await run_graph(
                info["doc"], info["ctx"], db=ws.dir / "runs.sqlite", input=text, resume=resume,
                thread_id=info["thread_id"], log_path=ws.dir / "run_log.jsonl", time_budget=ws.time_budget,
                on_event=lambda ev: self._push({"kind": "event", "run": run, "event": ev}))

        try:
            result = asyncio.run(execute())
            message = {"status": result.status, "error": result.error, "outputs": result.outputs}
        except (Exception, asyncio.CancelledError) as e:
            message = {"status": "failed", "error": f"{type(e).__name__}: {e}"}
        with self._lock:
            if stop.is_set():
                self._stopped(run)
            elif message["status"] == "waiting":
                info.update(thread_id=result.thread_id, paused=True)
                self._push({"kind": "waiting", "run": run, "thread_id": result.thread_id,
                            "interrupts": result.interrupts})
            else:
                self._runs.pop(run)
                self._push({"kind": "finished", "run": run, **message})


# ------------------------------------------------------------------ window


_SELFTEST_JS = """
new Promise(ready => (window.pywebview && window.pywebview.api && window.pywebview.api.version)
    ? ready() : window.addEventListener("pywebviewready", ready))
  .then(() => window.pywebview.api.version())
  .then(v => new Promise(done => {
    let tries = 0;  // the page shows its header once the catalog has loaded
    const look = () => document.querySelector("h1") || ++tries > 50 ? done(v + (document.querySelector("h1") ? " ui" : " no-ui")) : setTimeout(look, 100);
    look();
  }))
"""


def _packaged() -> str:
    """Parts that a packaged app can lack without any error at the start. Reads no saved credential."""
    import io

    import keyring
    from pypdf import PdfReader, PdfWriter
    from trafilatura import extract

    pdf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(pdf)
    page = extract("<html><body><article><p>" + "Some words of text. " * 30 + "</p></article></body></html>") or ""
    return " ".join([type(keyring.get_keyring()).__name__, "web" if "Some words" in page else "no-web",
                     "pdf" if len(PdfReader(pdf).pages) == 1 else "no-pdf"])


def _selftest(window: webview.Window, out_path: str) -> None:
    """Call the bridge from the page, write the result to out_path, then close."""
    done = threading.Event()
    box = {"result": "error: timed out"}

    def on_result(value: Any) -> None:
        box["result"] = value
        done.set()

    try:
        window.evaluate_js(_SELFTEST_JS, callback=on_result)
        done.wait(15)
        box["result"] = f"{box['result']} {_packaged()}"
    except Exception as e:  # noqa: BLE001 - reported in the file
        box["result"] = f"error: {type(e).__name__}: {e}"
    Path(out_path).write_text(str(box["result"]), encoding="utf-8")
    window.destroy()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    home = Path(argv[argv.index("--home") + 1]) if "--home" in argv else workspace.default_home()
    home.mkdir(parents=True, exist_ok=True)
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["SHOW_DEFAULT_MENUS"] = False
    debug = "--debug" in argv and not getattr(sys, "frozen", False)  # never DevTools in the built app

    holder: dict[str, webview.Window] = {}

    def push(msg: dict[str, Any]) -> None:
        if "w" in holder:
            holder["w"].evaluate_js(f"window.__citrusdesk_event && window.__citrusdesk_event({json.dumps(msg, default=str)})")

    api = Api(home, push)
    window = webview.create_window("CitrusDesk", html=page_html(), js_api=api, text_select=True, width=1100, height=760)
    api._window = window
    holder["w"] = window
    if "--selftest" in argv:
        out_path = argv[argv.index("--selftest") + 1]
        window.events.loaded += lambda: _selftest(window, out_path)
    webview.start(debug=debug, private_mode=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
