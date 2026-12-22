"""Web search and web pages.

Search is our own SearXNG (searxng.org, AGPL, a separate program) in one container in the
`tangerine-sandbox` distro. Unlike the code containers it has internet access, because it has to
ask the search engines. It has no published port: questions go in and answers come out through
`docker exec`. It is started for a research question and removed after it (or by itself after 2 hours).

Pages are fetched by this process, so only public addresses are allowed, and only text is kept.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import shutil
import socket
import subprocess
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from citrusdesk.isolation.docker import DISTRO, wsl

# version 2026.12.22-3d7dbb6a3; search engines change, so move this on when searches start to fail
IMAGE = "searxng/searxng@sha256:56b2e6d3c3d1ba7dc91d85404a84fadf9138e7ccb88bdd55571f2840390354e6"
NAME = "citrusdesk-search"
SETTINGS = """\
use_default_settings: true
general:
  enable_metrics: false
search:
  autocomplete: ""
  formats: [html, json]
server:
  limiter: false
  image_proxy: false
"""
# The secret only signs this container's own links, so a new random one each time is enough.
START = f"""
docker rm -f {NAME} >/dev/null 2>&1
mkdir -p /etc/tangerine/searxng && cat > /etc/tangerine/searxng/settings.yml
exec docker run --rm --name {NAME} --pull never --entrypoint sh --runtime "$(cat /etc/tangerine/runtime 2>/dev/null || echo runc)" \\
  --read-only --user searxng --cap-drop ALL --security-opt no-new-privileges \\
  --cpus 2 --memory 768m --memory-swap 768m --pids-limit 256 \\
  --tmpfs /tmp:rw,size=64m --tmpfs /var/cache/searxng:rw,size=64m,mode=1777 \\
  -v /etc/tangerine/searxng:/etc/searxng:ro \\
  -e SEARXNG_SECRET="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \\n')" {IMAGE} -c '(sleep 7200; kill 1) & exec /usr/local/searxng/entrypoint.sh'
"""
ASK = """
import json, sys, urllib.parse, urllib.request
q = urllib.parse.urlencode({"q": sys.stdin.read(), "format": "json"})
sys.stdout.buffer.write(urllib.request.urlopen("http://127.0.0.1:8080/search?" + q, timeout=20).read())
"""
PYTHON = "/usr/local/searxng/.venv/bin/python"
MAX_PAGE = 3_000_000  # bytes
ARXIV = re.compile(r"^https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})")


def problem() -> str | None:
    """None if web search is set up, else what to do."""
    try:
        done = wsl("docker", "image", "inspect", "-f", "ok", IMAGE, timeout=60)
    except Exception:  # noqa: BLE001 - no WSL, or it does not answer
        return "The sandbox is not ready, and web search runs in it."
    return None if done.stdout.strip() == b"ok" else "Not set up yet. Run: citrusdesk sandbox search"


def setup() -> None:
    done = wsl("docker", "pull", "-q", IMAGE, timeout=1800)
    if done.returncode:
        raise RuntimeError("the download failed: " + done.stderr.decode("utf-8", "replace").strip()[-300:])


async def start() -> None:
    # Not detached: Windows shuts an idle distro down, with its containers, unless a process stays connected to it.
    process = subprocess.Popen([shutil.which("wsl.exe") or "wsl", "-d", DISTRO, "-u", "root", "--exec", "sh", "-c", START],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert process.stdin
    process.stdin.write(SETTINGS.encode())
    process.stdin.close()
    for _ in range(40):  # it needs some seconds before it listens
        if process.poll() is not None:
            raise ValueError("web search did not start")
        up = await asyncio.to_thread(wsl, "docker", "exec", NAME, PYTHON, "-c",
                                     "import socket; socket.create_connection(('127.0.0.1', 8080), 1)", timeout=10)
        if up.returncode == 0:
            return
        await asyncio.sleep(0.5)
    raise ValueError("web search did not start in time")


def stop() -> None:
    try:
        wsl("docker", "rm", "-f", NAME, timeout=20)
    except Exception:  # noqa: BLE001 - it goes away with the distro anyway
        pass


async def find(query: str) -> list[dict[str, Any]]:
    """[{url, title, content, publishedDate, ...}], best first."""
    done = await asyncio.to_thread(wsl, "docker", "exec", "-i", NAME, PYTHON, "-c", ASK, input=query.encode(), timeout=30)
    if done.returncode:
        raise ValueError("web search gave no answer")
    return [r for r in json.loads(done.stdout)["results"] if str(r.get("url", "")).startswith(("http://", "https://"))]


# ---------------------------------------------------------------- pages


async def _public(url: str) -> bool:
    """False for this PC, the home network and anything else that is not the public internet."""
    # shortcut: the name is looked up again when connecting; pin the address if hostile DNS becomes a worry
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False
    return bool(found) and all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in found)


async def read(client: httpx.AsyncClient, url: str) -> str:
    """The main text of a page, or "" if it can't be read."""
    from trafilatura import extract

    for _ in range(5):  # redirects are followed by hand, so that each address is checked
        if not await _public(url):
            return ""
        async with client.stream("GET", url, follow_redirects=False) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers.get("location", ""))
                continue
            if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
                return ""  # shortcut: web PDFs are skipped; save them in the library instead
            body = b""
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > MAX_PAGE:
                    return ""
        text = await asyncio.to_thread(extract, body, include_comments=False) or ""
        return text if len(text) > 300 else ""  # "checking your browser" and cookie pages are this short
    return ""
