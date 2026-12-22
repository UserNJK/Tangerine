"""Reports: the saved form (docs/RESEARCH_API.md), files on disk, and the exports.

Each report is one JSON file, `research/<id>.json`, in the workspace folder.
"""

from __future__ import annotations

import re
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from citrusdesk import store
from citrusdesk.research.sources import Source
from citrusdesk.research.tex import escape

Mode = Literal["quick", "deep", "review"]
Mark = Literal["supported", "weak", "unsupported"]
BREAKS = r"[{}\\\s]"  # could end a BibTeX field or start a command
CITES = re.compile(r"\[(\d+(?:\s*[,;]\s*\d+)*)\]")


class Claim(BaseModel):
    text: str
    cites: list[int] = []
    mark: Mark = "unsupported"
    why: str = "Not checked."


class Block(BaseModel):
    type: Literal["heading", "paragraph"]
    text: str = ""
    claims: list[Claim] = []


class Turn(BaseModel):
    question: str
    blocks: list[Block] = []
    notes: list[str] = []


class Report(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str
    mode: Mode
    status: Literal["running", "done", "stopped", "failed"] = "running"
    created: float = Field(default_factory=time.time)
    updated: float = 0
    turns: list[Turn] = []
    sources: list[Source] = []


def save(folder: Path, report: Report) -> None:
    store.save(folder, "research", report)


def load(folder: Path, report_id: str) -> Report:
    return store.load(folder, "research", Report, report_id)


def listing(folder: Path) -> list[dict[str, Any]]:
    return store.listing(folder, "research", Report, {"id", "title", "mode", "status", "created", "updated"})


def parse_draft(text: str) -> list[Block]:
    """Headings and paragraphs; each sentence is one claim with its [n] citations."""
    # shortcut: splits at ". " before a capital, so "et al. Smith" splits too; use a sentence splitter if it matters
    blocks = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            blocks.append(Block(type="heading", text=line.lstrip("# ").strip("* ")))
            continue
        line = re.sub(r"^(?:[-*]|\d+\.)\s+", "", line).replace("**", "")
        line = re.sub(r"([.!?])((?:\s*\[[\d,;\s]+\])+)", r"\2\1", line)  # "text. [1]" becomes "text [1]."
        claims = []
        for sentence in re.split(r"(?<=[.!?])\s+(?=[^\sa-z])", line):
            cites = [int(n) for group in CITES.findall(sentence) for n in re.split(r"\s*[,;]\s*", group)]
            words = re.sub(r"\s+([.,;:!?])", r"\1", CITES.sub("", sentence)).strip()
            if re.search(r"\w", words):
                claims.append(Claim(text=words, cites=list(dict.fromkeys(cites))))
        if claims:
            blocks.append(Block(type="paragraph", claims=claims))
    return blocks


def markdown(report: Report) -> str:
    out = [f"# {report.title}"]
    for turn in report.turns:
        out.append(f"## {turn.question}")
        for block in turn.blocks:
            if block.type == "heading":
                out.append(f"### {block.text}")
                continue
            parts = []
            for c in block.claims:
                cites = "".join(f" [{n}]" for n in c.cites)
                parts.append(c.text + cites + ("" if c.mark == "supported" else f" **({c.mark}: {c.why})**"))
            out.append(" ".join(parts))
        out += [f"> {note}" for note in turn.notes]
    if report.sources:
        out.append("## Sources")
        out.append("\n".join(
            f"{s.n}. {', '.join(s.authors) or 'Unknown author'} ({s.year or 'no date'}). {s.title}."
            f"{f' {s.venue}.' if s.venue else ''} {s.url or ''}".rstrip() for s in report.sources))
    return "\n\n".join(out) + "\n"


def cite_key(s: Source) -> str:
    last = (s.authors[0].split() or [""])[-1] if s.authors else ""
    last = unicodedata.normalize("NFKD", last).encode("ascii", "ignore").decode()
    return f"{re.sub(r'[^A-Za-z]', '', last).lower() or 'source'}{s.year or ''}_{s.n}"


def bibtex(report: Report) -> str:
    entries = []
    for s in report.sources:
        journal = bool(s.venue) and s.venue != "arXiv"
        fields = {"title": s.title, "author": " and ".join(s.authors), "year": str(s.year or ""),
                  "journal" if journal else "howpublished": s.venue or ""}
        lines = [f"  {k} = {{{escape(v)}}}" for k, v in fields.items() if v]
        # a DOI or link must stay exact, so only drop what could end the field
        lines += [f"  {k} = {{{re.sub(BREAKS, '', v)}}}" for k, v in (("doi", s.doi), ("url", s.url)) if v]
        entries.append(f"@{'article' if journal else 'misc'}{{{cite_key(s)},\n" + ",\n".join(lines) + "\n}")
    return "\n\n".join(entries) + "\n"
