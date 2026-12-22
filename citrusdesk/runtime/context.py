"""What a run needs besides the graph: the folder, the audit log, models, a prompter."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from citrusdesk import ownfiles
from citrusdesk.graph.registry import ChatLLM
from citrusdesk.models.ollama import chat_model, embeddings
from citrusdesk.risk.approve import Prompter
from citrusdesk.risk.audit import AuditLog


@dataclass
class RunContext:
    folder: Path  # the workspace folder; files outside it are blocked
    audit: AuditLog
    # Asks a person about code found in the graph before the run starts
    # (@g.code functions that don't scan as low risk). None = refuse such code.
    prompter: Prompter | None = None
    model_factory: Callable[[ChatLLM], BaseChatModel] = chat_model
    embed_factory: Callable[[str], Embeddings] = embeddings
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    # "Always allow" answers for low/medium tools, keyed "agent.tool".
    allowed_always: set[str] = field(default_factory=set)
    # From the workspace: where model-written code runs, and what for.
    isolation: str = "folder"
    purpose: str = "general"
    enabled: frozenset[str] = frozenset()  # container types turned on in a locked-down workspace
    sandbox_unlocked: bool = False  # roe-eval with the sandbox turned off by passkey

    def inside(self, raw: str) -> Path:
        """Resolve a path against the folder. Raises PermissionError outside it (and logs the try)."""
        folder = self.folder.resolve()
        p = Path(raw)
        p = (p if p.is_absolute() else folder / p).resolve()
        if p != folder and folder not in p.parents:
            self.audit.record("blocked", run_id=self.run_id, result="blocked", reason="outside the workspace folder",
                              target=str(raw))
            raise PermissionError(f"{raw!r} is outside the workspace folder; blocked")
        if ownfiles.in_app(p):
            self.audit.record("blocked", run_id=self.run_id, result="blocked", reason="CitrusDesk's own files", target=str(raw))
            raise PermissionError(f"{raw!r} is part of CitrusDesk itself; blocked")
        return p
