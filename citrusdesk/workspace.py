"""Workspaces: a folder plus `.citrusdesk/workspaces/<name>/workspace.json`.

The `.citrusdesk/` folder lives where `citrusdesk new` was run. Phase 4 keeps only the
settings something uses today; others arrive with the features
that need them (model, allowed_containers, mcp_servers, credentials, permissions, shell).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from citrusdesk import ownfiles

def beside_app() -> Path | None:
    """The folder that holds the built app's folder. Workspaces and LaTeX can live there, so that all of it moves together."""
    return Path(sys.executable).resolve().parent.parent if getattr(sys, "frozen", False) else None


def default_home() -> Path:
    """`data` next to the app's folder when someone made that folder, or else CitrusDesk in the user folder."""
    top = beside_app()
    return top / "data" if top and (top / "data").is_dir() else Path.home() / "CitrusDesk"


ROOT = Path(".citrusdesk") / "workspaces"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
GRAPH_FILE = "graph.citrusdesk.json"


class Workspace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["sandbox"] = "sandbox"  # research and terminal workspaces come later
    folder: str  # the only folder its runs may read and write
    graph: str = GRAPH_FILE  # relative to the workspace's own directory
    isolation: Literal["folder", "container"] = "folder"  # where model-written code runs (docs/ISOLATION.md)
    purpose: Literal["general", "research", "roe-eval", "terminal"] = "general"
    time_budget: float | None = None  # seconds per run
    # roe-eval only: locked container types that are turned on (code.python, api.http, mcp.server)
    enabled: list[Literal["code.python", "api.http", "mcp.server"]] = []

    # roe-eval only: the sandbox was turned off with the passkey (Api.set_sandbox sets this, nothing else)
    sandbox_unlocked: bool = False

    @model_validator(mode="after")
    def _roe_eval_needs_container(self) -> Workspace:
        if self.purpose == "roe-eval" and self.isolation != "container" and not self.sandbox_unlocked:
            raise ValueError("roe-eval workspaces need isolation \"container\" (Docker)")
        return self

    def context(self, **kw: Any) -> Any:
        """The RunContext for a run in this workspace."""
        from citrusdesk.risk.audit import AuditLog
        from citrusdesk.runtime.context import RunContext

        return RunContext(folder=Path(self.folder), audit=AuditLog(self.audit_log), isolation=self.isolation,
                          purpose=self.purpose, enabled=frozenset(self.enabled),
                          sandbox_unlocked=self.sandbox_unlocked, **kw)

    # set when loaded, not stored
    _dir: Path = Path()

    def save(self, directory: Path) -> None:
        """A folder below the home folder is stored without the way to it, so the home folder can move to another drive."""
        home, folder = directory.resolve().parents[len(ROOT.parts)], Path(self.folder)
        stored = self.model_copy(update={"folder": folder.relative_to(home).as_posix() if folder.is_relative_to(home) else str(folder)})
        (directory / "workspace.json").write_text(stored.model_dump_json(indent=2) + "\n", encoding="utf-8")

    @property
    def dir(self) -> Path:
        return self._dir

    @property
    def graph_path(self) -> Path:
        return self._dir / self.graph

    @property
    def audit_log(self) -> Path:
        return self._dir / "audit.jsonl"


def workspace_dir(name: str, base: Path | None = None) -> Path:
    if not NAME.match(name):
        raise ValueError(f"bad workspace name {name!r}: use letters, digits, - and _")
    return (base or Path.cwd()) / ROOT / name


def check_project(folder: Path, home: Path) -> None:
    """A terminal workspace may change everything in its folder, so it can't be one that holds much more than a project."""
    folder, own = folder.resolve(), (home / ROOT).resolve()
    user = Path.home().resolve()
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()
    if folder == Path(folder.anchor) or folder == user or folder in user.parents or folder == windows or windows in folder.parents:
        raise ValueError(f"{folder} is too much for one project. Choose the folder of the project itself.")
    if ownfiles.in_app(folder) or any(folder in p.parents for p in ownfiles.app_folders()):
        raise ValueError("CitrusDesk itself is in that folder, and no agent may touch it. Choose another one.")
    if folder == own or folder in own.parents or own in folder.parents:
        raise ValueError("CitrusDesk keeps its own logs in that folder. Choose another one.")


def create(name: str, folder: Path, base: Path | None = None, **settings: Any) -> Workspace:
    d = workspace_dir(name, base)
    if d.exists():
        raise FileExistsError(f"workspace {name!r} already exists at {d}")
    folder = folder.resolve()
    if settings.get("purpose") == "terminal":
        check_project(folder, base or Path.cwd())
    ws = Workspace(folder=str(folder), **settings)  # checks the settings before anything is made
    folder.mkdir(parents=True, exist_ok=True)
    d.mkdir(parents=True)
    ws.save(d)
    empty = '{\n  "schema": "citrusdesk.graph/v1",\n  "graph": {"id": "%s", "recursion_limit": 25}\n}\n'
    (d / GRAPH_FILE).write_text(empty % name.replace("-", "_"), encoding="utf-8")
    return load(name, base)


def load(name: str, base: Path | None = None) -> Workspace:
    d = workspace_dir(name, base)
    path = d / "workspace.json"
    if not path.exists():
        raise FileNotFoundError(f"no workspace {name!r} here (looked for {path})")
    ws = Workspace.model_validate_json(path.read_text(encoding="utf-8"))
    ws._dir = d
    ws.folder = str((d.resolve().parents[len(ROOT.parts)] / ws.folder).resolve())  # an absolute folder stays as it is
    return ws
