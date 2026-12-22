"""Sources, and paper search. Official APIs only, inside their published limits (checked 2026-12-22):

- arXiv: one request every 3 seconds, one connection (info.arxiv.org/help/api/tou.html).
- Crossref, public pool: one list request per second, one at a time. The faster "polite"
  pool wants an email address; none is sent.

Only the search words leave the PC: no name, email or app name. What comes back is untrusted text.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from typing import Literal

import httpx
from pydantic import BaseModel

MAX_BYTES = 5_000_000
MAX_PASSAGE = 1500  # characters
SPACING = {"arxiv": 3.0, "crossref": 1.0}  # seconds between requests
LABELS = {"arxiv": "arXiv", "crossref": "Crossref", "web": "Web search", "library": "Your library"}
_last: dict[str, float] = {}  # across runs: the limits are per person, not per run

STOPWORDS = frozenset("a an and are as at be been by can could did do does for from had has have how in into is it its "
                      "may more most of on or should some such than that the their them there these they this to was "
                      "were what when where which while who why will with would about between".split())


class Source(BaseModel):
    n: int = 0  # its number in the report; 0 until it is used
    kind: Literal["paper", "web", "library"] = "paper"
    title: str
    authors: list[str] = []
    year: int | None = None
    venue: str | None = None
    url: str | None = None
    doi: str | None = None
    passage: str

    def key(self) -> str:
        """What makes two finds the same. A paper from two services has one title, but not always a DOI."""
        if self.kind == "web":
            return self.url or ""
        return self.document() + (self.venue or "" if self.kind == "library" else "")

    def document(self) -> str:
        """Two pages of one PDF are two sources, but only one document can vouch for a claim."""
        return self.key() if self.kind == "web" else re.sub(r"\W+", "", self.title.lower())


def keywords(text: str, limit: int = 6) -> list[str]:
    words = re.findall(r"[^\W_][\w-]*", text.lower())
    kept = [w for w in words if w not in STOPWORDS and len(w) > 1]
    return list(dict.fromkeys(kept or words))[:limit]


def clean(text: str | None) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()


class Searcher:
    """One per run. Keeps each service to one request at a time and to its spacing."""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.locks = {name: asyncio.Lock() for name in SPACING}

    async def get(self, service: str, url: str, params: dict[str, str]) -> bytes:
        async with self.locks[service]:
            for attempt in range(3):
                await asyncio.sleep(max(0.0, _last.get(service, 0.0) + SPACING[service] - time.monotonic()))
                try:
                    async with self.client.stream("GET", url, params=params) as r:
                        if r.status_code not in (429, 503):
                            r.raise_for_status()
                            body = b""
                            async for chunk in r.aiter_bytes():
                                body += chunk
                                if len(body) > MAX_BYTES:
                                    raise ValueError(f"{LABELS[service]} sent too much data")
                            return body
                        wait = r.headers.get("retry-after", "")
                finally:
                    _last[service] = time.monotonic()
                if attempt < 2:
                    await asyncio.sleep(min(float(wait) if wait.isdigit() else 5.0 * (attempt + 1), 15.0))
        raise ValueError(f"{LABELS[service]} is busy")

    async def arxiv(self, words: list[str], rows: int) -> list[Source]:
        found: list[Source] = []
        for used in (words[:5], words[:3]):  # every word must match, so try again with fewer; the topic comes first
            found = parse_arxiv(await self.get("arxiv", "https://export.arxiv.org/api/query", {
                "search_query": " AND ".join(f"all:{w}" for w in used), "max_results": str(rows)}))
            if found or len(words) <= 3:
                break
        return found

    async def arxiv_ids(self, ids: list[str]) -> list[Source]:
        return parse_arxiv(await self.get("arxiv", "https://export.arxiv.org/api/query",
                                          {"id_list": ",".join(ids), "max_results": str(len(ids))}))

    async def crossref(self, words: list[str], rows: int) -> list[Source]:
        return parse_crossref(await self.get("crossref", "https://api.crossref.org/works", {
            "query.bibliographic": " ".join(words), "rows": str(rows), "filter": "has-abstract:true",
            "select": "DOI,title,author,issued,container-title,abstract"}))


SEARCH: dict[str, Callable[[Searcher, list[str], int], Awaitable[list[Source]]]] = {
    "arxiv": Searcher.arxiv, "crossref": Searcher.crossref}


def parse_arxiv(body: bytes) -> list[Source]:
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    found = []
    for e in ET.fromstring(body).findall("a:entry", ns):
        title, passage = clean(e.findtext("a:title", "", ns)), clean(e.findtext("a:summary", "", ns))
        link = e.findtext("a:id", "", ns).strip()
        if not (title and passage and link.startswith(("http://arxiv.org/abs/", "https://arxiv.org/abs/"))):
            continue
        date = e.findtext("a:published", "", ns) or e.findtext("a:updated", "", ns)
        found.append(Source(title=title, passage=passage[:MAX_PASSAGE], venue="arXiv",
                            authors=[clean(a.findtext("a:name", "", ns)) for a in e.findall("a:author", ns)],
                            year=int(date[:4]) if date[:4].isdigit() else None,
                            url=link.replace("http://", "https://", 1), doi=e.findtext("x:doi", None, ns)))
    return found


def parse_crossref(body: bytes) -> list[Source]:
    found = []
    for item in json.loads(body)["message"]["items"]:
        title, passage = clean(" ".join(item.get("title") or [])), clean(item.get("abstract"))
        doi = item.get("DOI")
        if not (title and passage and doi):
            continue  # without a passage nothing can be checked against it
        names = [clean(f"{a.get('given', '')} {a.get('family', '')}") or clean(a.get("name"))
                 for a in item.get("author") or []]
        date = (item.get("issued") or {}).get("date-parts") or [[None]]
        found.append(Source(title=title, passage=passage[:MAX_PASSAGE], doi=doi, url=f"https://doi.org/{doi}",
                            authors=[n for n in names if n], year=date[0][0] if date[0] else None,
                            venue=clean(" ".join(item.get("container-title") or [])) or None))
    return found
