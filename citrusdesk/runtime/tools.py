"""What tool-capable containers do, used both as flow nodes and as Agent tools.

Every path is checked against the workspace folder. Secrets come from Windows
Credential Manager by name, and each use is written to the audit log.
"""

from __future__ import annotations

import base64
import csv
import json
import math
import sqlite3
import time
import urllib.error
import urllib.request
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool

from citrusdesk import credentials
from citrusdesk.graph import registry as reg
from citrusdesk.runtime.context import RunContext

MAX_READ = 20_000  # characters returned to the model
HTTP_TIMEOUT = 60


def make_tool(cid: str, cfg: reg.ContainerType, ctx: RunContext, source: str | None = None) -> BaseTool:
    """`source`: the approved code, for Python containers."""
    if isinstance(cfg, reg.FileRead):
        return _file_read(cid, cfg, ctx)
    if isinstance(cfg, reg.FileWrite):
        return _file_write(cid, cfg, ctx)
    if isinstance(cfg, reg.HTTPRequest):
        return _http_tool(cid, cfg, ctx)
    if isinstance(cfg, reg.VectorStore):
        return _vector_tool(cid, cfg, ctx)
    if isinstance(cfg, reg.Python) and source is not None:
        return _python_tool(cid, cfg, ctx, source)
    raise NotImplementedError(f"{cfg.type_id} can't be used as a tool")


def _cut(text: str) -> str:
    return text if len(text) <= MAX_READ else text[:MAX_READ] + f"\n[... cut at {MAX_READ} characters]"


# ---------------------------------------------------------------- files


def read_text(ctx: RunContext, path: str) -> str:
    return _cut(ctx.inside(path).read_text(encoding="utf-8", errors="replace"))


def write_text(ctx: RunContext, path: str, content: str, mode: str) -> str:
    p = ctx.inside(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a" if mode == "append" else "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    return f"wrote {len(content)} characters to {path}"


def _file_read(cid: str, cfg: reg.FileRead, ctx: RunContext) -> BaseTool:
    fixed = cfg.path

    def read_file(path: str = "") -> str:
        """Read a text file inside the workspace folder. `path` is relative to the folder."""
        try:
            return read_text(ctx, fixed or path)
        except (OSError, PermissionError) as e:
            return f"error: {e}"

    desc = f"Read the file {fixed!r} in the workspace folder." if fixed else read_file.__doc__ or ""
    return StructuredTool.from_function(read_file, name=cid, description=desc)


def _file_write(cid: str, cfg: reg.FileWrite, ctx: RunContext) -> BaseTool:
    fixed, mode = cfg.path, cfg.mode

    def write_file(content: str, path: str = "") -> str:
        """Write text to a file inside the workspace folder. `path` is relative to the folder."""
        try:
            return write_text(ctx, fixed or path, content, mode)
        except (OSError, PermissionError) as e:
            return f"error: {e}"

    desc = (f"{'Append' if mode == 'append' else 'Write'} text to the file {fixed!r} in the workspace folder."
            if fixed else write_file.__doc__ or "")
    return StructuredTool.from_function(write_file, name=cid, description=desc)


# ---------------------------------------------------------------- HTTP


def secret(ctx: RunContext, cid: str, name: str | None) -> str:
    if not name:
        raise credentials.MissingCredential(f"{cid}: this auth type needs a credential name")
    value = credentials.get(name)
    ctx.audit.record("credential_use", run_id=ctx.run_id, container_id=cid, result="ok", name=name)
    return value


def http_call(ctx: RunContext, cid: str, cfg: reg.HTTPRequest, body: Any = None, url: str = "") -> dict[str, Any]:
    url = cfg.url or url
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError(f"only http and https URLs are allowed, not {url!r}")  # urllib also opens file://
    headers = {"User-Agent": "citrusdesk", **cfg.headers}
    if cfg.auth == "bearer":
        headers["Authorization"] = "Bearer " + secret(ctx, cid, cfg.credential)
    elif cfg.auth == "api_key":
        headers["X-API-Key"] = secret(ctx, cid, cfg.credential)  # shortcut: fixed header name; add a setting when an API needs another
    elif cfg.auth == "basic":
        headers["Authorization"] = "Basic " + base64.b64encode(secret(ctx, cid, cfg.credential).encode()).decode()
    elif cfg.auth == "oauth2":
        raise NotImplementedError("OAuth2 sign-in comes with the app containers (phase 9)")
    data = None
    if body is not None and cfg.method != "GET":
        data = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=headers, method=cfg.method)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:  # noqa: S310 - scheme checked above
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed: Any = json.loads(text)
    except ValueError:
        parsed = _cut(text)
    return {"status": status, "body": parsed}


def _http_tool(cid: str, cfg: reg.HTTPRequest, ctx: RunContext) -> BaseTool:
    async def http_request(body: dict[str, Any] | None = None, url: str = "") -> str:
        import asyncio

        try:
            return _cut(json.dumps(await asyncio.to_thread(http_call, ctx, cid, cfg, body, url), ensure_ascii=False))
        except Exception as e:  # noqa: BLE001 - the model sees the error instead of the run failing
            return f"error: {e}"

    where = f"{cfg.method} {cfg.url}" if cfg.url else f"{cfg.method} to a URL you give"
    return StructuredTool.from_function(coroutine=http_request, name=cid,
                                        description=f"HTTP request: {where}. `body` is sent as JSON.")


# ---------------------------------------------------------------- vector store


def _store_path(ctx: RunContext, cfg: reg.VectorStore) -> Any:
    if cfg.backend != "local":
        raise NotImplementedError(f"the {cfg.backend} backend is not installed; use backend 'local'")
    return ctx.inside(f".citrusdesk/vectors/{cfg.collection}.json")


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


async def vector_op(ctx: RunContext, cfg: reg.VectorStore, documents: Any = None, query: str = "") -> list[dict[str, Any]]:
    """Insert `documents` (text or list of texts), then return the top matches for `query`."""
    # shortcut: one JSON file, brute-force search; fine to ~10k documents, use lancedb beyond that
    path = _store_path(ctx, cfg)
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    emb = ctx.embed_factory(cfg.embedding_model)
    docs = [documents] if isinstance(documents, str) else [str(d) for d in documents or []]
    if docs:
        vectors = await emb.aembed_documents(docs)
        rows += [{"text": t, "vector": v} for t, v in zip(docs, vectors, strict=True)]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows), encoding="utf-8")
    if not query:
        return []
    q = await emb.aembed_query(query)
    scored = sorted(({"text": r["text"], "score": round(_cosine(q, r["vector"]), 4)} for r in rows),
                    key=lambda r: r["score"], reverse=True)
    return scored[: cfg.top_k]


def _vector_tool(cid: str, cfg: reg.VectorStore, ctx: RunContext) -> BaseTool:
    async def vector_store(query: str = "", documents: list[str] | None = None) -> str:
        try:
            return json.dumps(await vector_op(ctx, cfg, documents, query), ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"

    return StructuredTool.from_function(
        coroutine=vector_store, name=cid,
        description=f"Search the '{cfg.collection}' document store with `query`; add texts with `documents`.")


# ---------------------------------------------------------------- Python


def python_outputs(cid: str, cfg: reg.Python, result: Any) -> dict[str, Any]:
    if len(cfg.outputs) == 1:
        return {cfg.outputs[0]: result}
    if not isinstance(result, dict) or set(result) - set(cfg.outputs):
        raise ValueError(f"{cid}: the code must return a dict with keys {cfg.outputs}")
    return {k: result.get(k) for k in cfg.outputs}


def _python_tool(cid: str, cfg: reg.Python, ctx: RunContext, source: str) -> BaseTool:
    from citrusdesk.runtime.pyrun import run_code

    async def python_code(**kwargs: Any) -> str:
        import asyncio

        try:
            result = await asyncio.to_thread(run_code, source, cfg.code, kwargs, str(ctx.folder),
                                             isolation=ctx.isolation)
            return _cut(json.dumps(python_outputs(cid, cfg, result), ensure_ascii=False, default=str))
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"

    schema = {"type": "object", "properties": {n: {} for n in cfg.inputs}, "required": list(cfg.inputs)}
    return StructuredTool.from_function(coroutine=python_code, name=cid, args_schema=schema,
                                        description=f"Run the Python function {cfg.code}({', '.join(cfg.inputs)}).")


# ---------------------------------------------------------------- metrics


def log_metrics(ctx: RunContext, cfg: reg.MetricLogger, metrics: Any) -> int:
    if not isinstance(metrics, dict):
        metrics = {"value": metrics}
    now = time.time()
    rows = [(cfg.run_name, ctx.run_id, now, str(k), json.dumps(v)) for k, v in metrics.items()]
    path = ctx.inside(cfg.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if cfg.target == "csv":
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["run_name", "run_id", "time", "key", "value"])
            w.writerows(rows)
    else:
        db = sqlite3.connect(path)
        try:
            with db:  # commits; closing is separate, or Windows keeps the file locked
                db.execute("create table if not exists metrics (run_name text, run_id text, time real, key text, value text)")
                db.executemany("insert into metrics values (?, ?, ?, ?, ?)", rows)
        finally:
            db.close()
    return len(rows)
