"""The person's own papers and notes: PDF, Markdown and text files in `<workspace folder>/library`.

Text and embeddings are kept in `library/.index.json`, so each file is read once, until it changes.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from citrusdesk.research.sources import MAX_PASSAGE, Source

TYPES = (".pdf", ".md", ".txt")
MAX_PAGES = 400  # per PDF


def files(folder: Path) -> list[Path]:
    root = folder / "library"
    return sorted(p for p in root.rglob("*") if p.suffix.lower() in TYPES and p.is_file() and not p.is_symlink())


def chunks(text: str, size: int = MAX_PASSAGE) -> list[str]:
    """Pieces of at most `size` characters, cut between sentences where possible."""
    out = [""]
    for part in re.split(r"(?<=[.!?])\s+|\n\s*\n", text):
        part = re.sub(r"\s+", " ", part or "").strip()
        while len(part) > size:
            out += [part[:size], ""]
            part = part[size:]
        if len(out[-1]) + len(part) + 1 > size:
            out.append("")
        out[-1] = f"{out[-1]} {part}".strip()
    return [c for c in out if len(c) > 40]  # page numbers and stray lines are no use as passages


def _parts(path: Path) -> list[tuple[str, str]]:
    """[(where, passage)]"""
    if path.suffix.lower() != ".pdf":
        return [("", c) for c in chunks(path.read_text(encoding="utf-8", errors="replace"))]
    from pypdf import PdfReader

    pages = PdfReader(path).pages
    return [(f"page {i + 1}", c) for i in range(min(len(pages), MAX_PAGES)) for c in chunks(pages[i].extract_text())]


def _load(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def update(folder: Path) -> tuple[dict[str, Any], list[str]]:
    """The index with the text of new and changed files, and the names of files without readable text."""
    old, new, unread = _load(folder / "library" / ".index.json"), {}, []
    for path in files(folder):
        name, stat = path.relative_to(folder / "library").as_posix(), path.stat()
        stamp = [stat.st_mtime, stat.st_size]
        if name in old and old[name]["stamp"] == stamp:
            new[name] = old[name]
        else:
            try:
                parts = _parts(path)
            except Exception:  # noqa: BLE001 - pypdf raises many kinds of error on damaged files
                parts = []
            new[name] = {"stamp": stamp, "parts": parts, "vectors": None}
        if not new[name]["parts"]:
            unread.append(name)
    return new, unread


async def embed(folder: Path, index: dict[str, Any], embedder: Callable[[list[str]], Awaitable[list[list[float]]]],
                say: Callable[[str], None]) -> None:
    """Fills in missing vectors and saves after each file, so a stopped run keeps its work."""
    # shortcut: one JSON file, compared one by one; fine to about 10,000 passages, use a vector database beyond that
    path = folder / "library" / ".index.json"
    for name, entry in index.items():
        if entry["vectors"] is None:
            say(name)
            entry["vectors"] = await embedder([f"search_document: {name}. {text}" for _, text in entry["parts"]])
            part = path.with_suffix(".part")
            part.write_text(json.dumps({k: v for k, v in index.items() if v["vectors"] is not None}), encoding="utf-8")
            os.replace(part, path)


def nearest(index: dict[str, Any], query: list[float], rows: int, score: Callable[[list[float], list[float]], float]) -> list[Source]:
    found = [(score(query, vector), name, where, text) for name, entry in index.items()
             for (where, text), vector in zip(entry["parts"], entry["vectors"], strict=True)]
    return [Source(kind="library", title=name, venue=where or None, passage=text)
            for _, name, where, text in sorted(found, reverse=True)[:rows]]
