"""The desktop UI's safety limits, checked on the source and the built page."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from citrusdesk.app.app import page_html

UI = Path(__file__).parent.parent / "ui"
SOURCES = sorted(p for p in (UI / "src").rglob("*") if p.is_file())

# Raw HTML from a model, code from text, network calls, and remote files.
FORBIDDEN = [r"dangerouslySetInnerHTML", r"\b(inner|outer)HTML\b", r"insertAdjacentHTML", r"document\.write",
             r"\beval\s*\(", r"new\s+Function\b", r"srcDoc", r"<iframe",
             r"\bfetch\s*\(", r"XMLHttpRequest", r"WebSocket", r"EventSource", r"sendBeacon",
             r"https?://(?!www\.w3\.org/)"]


def problems(text: str) -> list[str]:
    return [p for p in FORBIDDEN if re.search(p, text)]


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_ui_source_has_no_raw_html_code_or_network(path):
    assert problems(path.read_text(encoding="utf-8")) == []


def test_the_guard_catches_a_bad_line():
    assert problems("<p dangerouslySetInnerHTML={{__html: text}} />")
    assert problems('fetch("/x")') and problems('import "https://cdn.example/x.js"')
    assert problems('<svg xmlns="http://www.w3.org/2000/svg" />') == []


def test_the_policy_is_exactly_this():
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', page_html())[1]
    assert re.sub(r"'sha256-[^']+'", "HASH", csp) == (
        "default-src 'none'; script-src HASH; style-src HASH; img-src data:; base-uri 'none'; form-action 'none'")


def test_ui_dependencies_are_the_approved_ones():
    """A new package needs the owner's yes first; then add it here."""
    package = json.loads((UI / "package.json").read_text(encoding="utf-8"))
    assert set(package["dependencies"]) == {"@xyflow/react", "react", "react-dom"}
    assert set(package["devDependencies"]) == {"@vitejs/plugin-react", "vite"}