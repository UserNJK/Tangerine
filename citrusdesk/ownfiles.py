"""Which folders hold CitrusDesk itself. No agent may read or change them, with the sandbox on or off.

File tools check here (`RunContext.inside`). Programs that agents start are kept out by Windows (isolation/low.py).
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_app(folder: Path) -> bool:
    """A copy of CitrusDesk: its source, or the built program. Also a copy that is not the one that runs now."""
    return (folder / "citrusdesk" / "ownfiles.py").is_file() or (
        (folder / "CitrusDesk.exe").is_file() and (folder / "_internal").is_dir()) or (
        folder.name.lower() == "citrusdesk" and (folder / "ownfiles.py").is_file())


def root() -> Path:
    """The folder of the CitrusDesk that runs now."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    package = Path(__file__).resolve().parent
    return package.parent if (package.parent / "pyproject.toml").is_file() else package


def app_folders() -> list[Path]:
    """The running CitrusDesk, and copies beside it, such as its source next to the built program."""
    own = root()
    return [own, *(p for p in own.parent.iterdir() if p != own and p.is_dir() and is_app(p))]


def in_app(path: Path) -> bool:
    own = root()
    return path == own or own in path.parents or any(is_app(p) for p in (path, *path.parents))
