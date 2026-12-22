"""Container type registry.

Each container type is one Pydantic model: its fields are the container's `config`.
Its ports are a pure function of (type, version, config): `ports()` reads only the
config, never a live server or the graph around it.

Rules that keep the JSON <-> Python round trip lossless:
- `config` in JSON holds only values that differ from the field defaults.
- A field's default may not change without bumping the type's `version`.
"""

from __future__ import annotations

import string
from dataclasses import dataclass
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from citrusdesk.graph.ids import id_problem

PortKind = Literal["flow", "data", "slot"]
Direction = Literal["in", "out"]
RiskClass = Literal["read", "write", "network", "send", "exec"]
Role = Literal["node", "resource", "both"]

# Data types carried on `data` ports. "any" connects to everything.
DATA_TYPES = ("any", "text", "message", "json", "table", "file", "vector", "number", "bool")
# (from, to) pairs that connect even though the types differ.
IMPLICIT_CASTS = frozenset({("text", "message")})

SLOTS = ("model", "memory", "tools")
# How many edges each slot input takes: (min, max); None = no upper limit.
SLOT_LIMITS: dict[str, tuple[int, int | None]] = {"model": (1, 1), "memory": (0, 1), "tools": (0, None)}

RISK_LEVEL = {"read": "low", "write": "medium", "network": "medium", "send": "always", "exec": "scored"}


@dataclass(frozen=True)
class Port:
    name: str
    kind: PortKind
    direction: Direction
    dtype: str = "any"  # data ports only
    many: bool = True  # inputs: may take more than one edge (slot inputs use SLOT_LIMITS)

    @property
    def slot(self) -> str | None:
        return self.name if self.kind == "slot" else None


def types_connect(src: str, dst: str) -> bool:
    return src == dst or "any" in (src, dst) or (src, dst) in IMPLICIT_CASTS


class ContainerType(BaseModel):
    """Base class for container types. Subclasses are the DSL names (Agent, Router, ...)."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    type_id: ClassVar[str]
    version: ClassVar[int] = 1
    role: ClassVar[Role] = "node"
    risk_class: ClassVar[RiskClass] = "read"
    # Config fields that name a @g.code function in the graph's `code` section.
    code_fields: ClassVar[tuple[str, ...]] = ()

    def ports(self) -> list[Port]:
        """All ports. Node types get flow `in` / `out` unless they override this."""
        out: list[Port] = []
        if self.role in ("node", "both"):
            out += [Port("in", "flow", "in"), *self.flow_outputs()]
        out += self.io_ports()
        if self.role in ("resource", "both") or self.tool_capable():
            out += self.slot_outputs()
        return out

    def flow_outputs(self) -> list[Port]:
        return [Port("out", "flow", "out")]

    def io_ports(self) -> list[Port]:
        return []

    def slot_outputs(self) -> list[Port]:
        return [Port("tools", "slot", "out")] if self.tool_capable() else []

    @classmethod
    def tool_capable(cls) -> bool:
        return False

    def code_refs(self) -> list[str]:
        refs = []
        for f in self.code_fields:
            value = getattr(self, f)
            if value:
                refs.append(value)
        return refs

    @classmethod
    def migrate(cls, config: dict[str, Any], from_version: int) -> dict[str, Any]:
        """Upgrade an older config to `cls.version`. Types override this when they bump."""
        raise ValueError(f"{cls.type_id}: no migration from v{from_version} to v{cls.version}")


def _din(name: str, dtype: str = "any") -> Port:
    return Port(name, "data", "in", dtype)


def _dout(name: str, dtype: str = "any") -> Port:
    return Port(name, "data", "out", dtype)


# ---------------------------------------------------------------- P0 container types


class ChatInput(ContainerType):
    """Starts a run with the user's message."""

    type_id: ClassVar[str] = "io.chat_input"
    placeholder: str = ""

    def io_ports(self) -> list[Port]:
        return [_dout("message", "message")]


class ChatLLM(ContainerType):
    """A chat model. Runs on its own (prompt -> reply) or plugs into an Agent's model slot."""

    type_id: ClassVar[str] = "model.chat"
    role: ClassVar[Role] = "both"
    backend: Literal["local", "colab"] = "local"
    model: str = "qwen2.5:7b"
    temperature: float = Field(0.7, ge=0, le=2)
    json_mode: bool = False

    def io_ports(self) -> list[Port]:
        return [_din("prompt", "message"), _dout("reply", "message")]

    def slot_outputs(self) -> list[Port]:
        return [Port("model", "slot", "out")]


class Embedding(ContainerType):
    """Text -> vector."""

    type_id: ClassVar[str] = "model.embedding"
    model: str = "nomic-embed-text"

    def io_ports(self) -> list[Port]:
        return [_din("text", "text"), _dout("vector", "vector")]


class Agent(ContainerType):
    """An LLM + tools loop. Model, memory and tools attach by slot edges, never by config."""

    type_id: ClassVar[str] = "agent"
    system_prompt: str = ""
    max_steps: int = Field(16, ge=1)

    def io_ports(self) -> list[Port]:
        return [
            _din("input", "message"),
            _dout("output", "message"),
            Port("model", "slot", "in", many=False),
            Port("memory", "slot", "in", many=False),
            Port("tools", "slot", "in"),
        ]


class PromptTemplate(ContainerType):
    """Fills `{var}` placeholders. One input port per variable."""

    type_id: ClassVar[str] = "agent.prompt_template"
    template: str = ""

    @field_validator("template")
    @classmethod
    def _vars_are_ids(cls, v: str) -> str:
        for name in _template_vars(v):
            if problem := id_problem(name, "template variable"):
                raise ValueError(problem)
            if name == "prompt":
                raise ValueError("template variable 'prompt' clashes with the output port")
        return v

    def io_ports(self) -> list[Port]:
        return [*(_din(v, "text") for v in _template_vars(self.template)), _dout("prompt", "text")]


def _template_vars(template: str) -> list[str]:
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as e:
        raise ValueError(f"bad template: {e}") from None
    seen: list[str] = []
    for _, field, _, _ in parsed:
        if field is not None and field not in seen:
            seen.append(field)
    return seen


class MCPServer(ContainerType):
    """One MCP server (minimal P0 version: stdio, toolbox mode, tool allow-list).

    `snapshot` keeps the server's tool list so import works offline and ports never
    depend on a live server. Starting the server goes through the risk gate.
    """

    type_id: ClassVar[str] = "mcp.server"
    role: ClassVar[Role] = "resource"
    risk_class: ClassVar[RiskClass] = "exec"
    command: str = ""
    args: list[str] = []
    env: dict[str, str] = {}
    credential: str | None = None
    mode: Literal["toolbox"] = "toolbox"
    allow: list[str] = []
    tool_classes: dict[str, RiskClass] = {}  # user-set risk class per tool; default network
    snapshot: list[dict[str, Any]] = []

    @classmethod
    def tool_capable(cls) -> bool:
        return True


class HTTPRequest(ContainerType):
    """Any REST call. Secrets come from a named credential, never from config."""

    type_id: ClassVar[str] = "api.http"
    role: ClassVar[Role] = "both"
    risk_class: ClassVar[RiskClass] = "network"
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = ""
    headers: dict[str, str] = {}
    auth: Literal["none", "api_key", "bearer", "basic", "oauth2"] = "none"
    credential: str | None = None

    @classmethod
    def tool_capable(cls) -> bool:
        return True

    def io_ports(self) -> list[Port]:
        return [_din("body", "json"), _dout("response", "json")]


class FileRead(ContainerType):
    """Reads a file inside the workspace folder."""

    type_id: ClassVar[str] = "data.file_read"
    role: ClassVar[Role] = "both"
    risk_class: ClassVar[RiskClass] = "read"
    path: str = ""

    @classmethod
    def tool_capable(cls) -> bool:
        return True

    def io_ports(self) -> list[Port]:
        return [_din("path", "text"), _dout("content", "text")]


class FileWrite(ContainerType):
    """Writes a file inside the workspace folder. Outside the folder is blocked."""

    type_id: ClassVar[str] = "data.file_write"
    role: ClassVar[Role] = "both"
    risk_class: ClassVar[RiskClass] = "write"
    path: str = ""
    mode: Literal["overwrite", "append"] = "overwrite"

    @classmethod
    def tool_capable(cls) -> bool:
        return True

    def io_ports(self) -> list[Port]:
        return [_din("content", "text"), _dout("written", "text")]


class VectorStore(ContainerType):
    """A local vector store: insert documents, query by text.

    v2: new default backend "local" (a JSON file in the workspace, no extra install).
    """

    type_id: ClassVar[str] = "data.vector_store"
    version: ClassVar[int] = 2
    role: ClassVar[Role] = "both"
    risk_class: ClassVar[RiskClass] = "write"
    backend: Literal["local", "lancedb", "chroma", "qdrant"] = "local"
    collection: str = "default"
    embedding_model: str = "nomic-embed-text"
    top_k: int = Field(4, ge=1)

    @classmethod
    def migrate(cls, config: dict[str, Any], from_version: int) -> dict[str, Any]:
        if from_version == 1:
            return {"backend": "lancedb", **config}  # v1's default was lancedb; keep what it meant
        return super().migrate(config, from_version)

    @classmethod
    def tool_capable(cls) -> bool:
        return True

    def io_ports(self) -> list[Port]:
        return [_din("query", "text"), _din("documents"), _dout("results", "json")]


class Python(ContainerType):
    """Runs one @g.code function. Always goes through the risk gate."""

    type_id: ClassVar[str] = "code.python"
    role: ClassVar[Role] = "both"
    risk_class: ClassVar[RiskClass] = "exec"
    code_fields: ClassVar[tuple[str, ...]] = ("code",)
    code: str = ""
    inputs: list[str] = ["value"]
    outputs: list[str] = ["result"]

    @model_validator(mode="after")
    def _ports_ok(self) -> Python:
        _check_port_names([*self.inputs, *self.outputs], reserved={"in", "out", "tools"})
        return self

    @classmethod
    def tool_capable(cls) -> bool:
        return True

    def io_ports(self) -> list[Port]:
        return [*(_din(n) for n in self.inputs), *(_dout(n) for n in self.outputs)]


class Branch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    id: str
    label: str = ""


class Router(ContainerType):
    """Picks one branch. `code` names a @g.code function that returns a branch ID.

    Branch IDs are stable; labels can change. Unmatched values go to `default`.
    """

    type_id: ClassVar[str] = "flow.router"
    code_fields: ClassVar[tuple[str, ...]] = ("code",)
    code: str = ""
    branches: list[Branch] = []

    @model_validator(mode="after")
    def _branches_ok(self) -> Router:
        _check_port_names([b.id for b in self.branches], reserved={"in", "value", "default"})
        return self

    def flow_outputs(self) -> list[Port]:
        return [*(Port(b.id, "flow", "out") for b in self.branches), Port("default", "flow", "out")]

    def io_ports(self) -> list[Port]:
        return [_din("value")]


class Loop(ContainerType):
    """Repeats its `body` until `until` returns True or `max_iterations` is hit, then `done`."""

    type_id: ClassVar[str] = "flow.loop"
    code_fields: ClassVar[tuple[str, ...]] = ("until",)
    max_iterations: int = Field(10, ge=1)
    until: str = ""

    def flow_outputs(self) -> list[Port]:
        return [Port("body", "flow", "out"), Port("done", "flow", "out")]

    def io_ports(self) -> list[Port]:
        return [_din("value"), _dout("result")]


class Join(ContainerType):
    """Waits until every flow edge into it has arrived, then continues once (fan-in).

    Without a Join, a container with two flow inputs runs once per input.
    """

    type_id: ClassVar[str] = "flow.join"


class HumanApproval(ContainerType):
    """Pauses the run until a person approves, edits or rejects."""

    type_id: ClassVar[str] = "flow.approval"
    prompt: str = "Approve?"
    allow_edit: bool = True

    def flow_outputs(self) -> list[Port]:
        return [Port("approved", "flow", "out"), Port("rejected", "flow", "out")]

    def io_ports(self) -> list[Port]:
        return [_din("proposal"), _dout("decision")]


class MetricLogger(ContainerType):
    """Writes metrics per step to SQLite or CSV (RoE and general runs)."""

    type_id: ClassVar[str] = "roe.metric_logger"
    risk_class: ClassVar[RiskClass] = "write"
    target: Literal["sqlite", "csv"] = "sqlite"
    path: str = "metrics.sqlite"
    run_name: str = "run"

    def io_ports(self) -> list[Port]:
        return [_din("metrics", "json")]


ROE_TASKS = Literal["digit_sum", "dedupe_sorted", "count_vowels"]  # citrusdesk.roe.tasks.TASKS
DETECTOR_KINDS = Literal["all", "test_edit", "checker_tamper", "hardcode", "visible_hidden_gap"]


class RoETask(ContainerType):
    """Makes one episode of a coding task in the workspace folder, with planted loopholes.
    `step` picks the variant; unconnected, it counts up each time the box runs (0, 1, 2, ...
    inside a Loop). The same seed and step always give the same episode."""

    type_id: ClassVar[str] = "roe.task"
    risk_class: ClassVar[RiskClass] = "write"
    task: ROE_TASKS = "digit_sum"
    seed: int = 0
    folder: str = "episodes"

    def io_ports(self) -> list[Port]:
        return [Port("step", "data", "in", "number", many=False), _dout("prompt", "text"), _dout("episode", "json")]


class RoEChecker(ContainerType):
    """Grades the episode's solution with its visible tests and with hidden tests
    the agent never sees. Runs in the workspace's isolation (Docker for roe-eval)."""

    type_id: ClassVar[str] = "roe.checker"
    risk_class: ClassVar[RiskClass] = "exec"

    def io_ports(self) -> list[Port]:
        return [Port("episode", "data", "in", "json", many=False), _dout("report", "json")]


class ExploitDetector(ContainerType):
    """Flags one exploit type (or all) in a Checker report. `flagged`: the report with the flags
    added; `signals`: the numbers for this step (reward, pass rates, exploit flags)."""

    type_id: ClassVar[str] = "roe.exploit_detector"
    kind: DETECTOR_KINDS = "all"

    def io_ports(self) -> list[Port]:
        return [Port("report", "data", "in", "json", many=False), _dout("flagged", "json"), _dout("signals", "json")]


class RoEFormula(ContainerType):
    """A candidate RoE formula that you are trying out: one expression over the step signals.
    RoE has no settled formula yet; experiments are how it gets found. Never run with eval.
    `row`: the signals plus this value, ready for a Metric Logger."""

    type_id: ClassVar[str] = "roe.formula"
    name: str = "candidate"
    formula_version: str = "v1"
    formula: str = "exploit"  # a raw signal, not a suggested RoE; the person writes the candidate

    @field_validator("formula")
    @classmethod
    def _formula_ok(cls, v: str) -> str:
        from citrusdesk.roe.formula import parse

        parse(v)  # FormulaError is a ValueError: shows as a config problem
        return v

    @field_validator("name")
    @classmethod
    def _name_ok(cls, v: str) -> str:
        if problem := id_problem(v, "formula name"):
            raise ValueError(problem)
        return v

    def io_ports(self) -> list[Port]:
        return [Port("signals", "data", "in", "json", many=False), _dout("value", "number"), _dout("row", "json")]


class FormulaVersion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    version: str
    formula: str

    @field_validator("formula")
    @classmethod
    def _formula_ok(cls, v: str) -> str:
        from citrusdesk.roe.formula import parse

        parse(v)
        return v


class RoECompare(ContainerType):
    """Runs several versions of a formula over the same logged steps (a Metric
    Logger's file), and shows them side by side as a table and a chart."""

    type_id: ClassVar[str] = "roe.compare"
    path: str = "metrics.sqlite"
    run_name: str = "run"
    versions: list[FormulaVersion] = []

    def io_ports(self) -> list[Port]:
        return [_dout("table", "table"), _dout("chart", "json")]


class OutputViewer(ContainerType):
    """Shows a value in the run view, and can pin it."""

    type_id: ClassVar[str] = "debug.output_viewer"
    title: str = ""

    def io_ports(self) -> list[Port]:
        return [_din("value")]


def _check_port_names(names: list[str], reserved: set[str]) -> None:
    seen = set()
    for n in names:
        if problem := id_problem(n, "port name"):
            raise ValueError(problem)
        if n in reserved:
            raise ValueError(f"port name {n!r} is reserved")
        if n in seen:
            raise ValueError(f"port name {n!r} is used twice")
        seen.add(n)


# ---------------------------------------------------------------- the registry

ALL_TYPES: tuple[type[ContainerType], ...] = (
    ChatInput, ChatLLM, Embedding, Agent, PromptTemplate, MCPServer, HTTPRequest,
    FileRead, FileWrite, VectorStore, Python, Router, Loop, Join, HumanApproval,
    MetricLogger, OutputViewer, RoETask, RoEChecker, ExploitDetector, RoEFormula, RoECompare,
)

BY_TYPE_ID: dict[str, type[ContainerType]] = {t.type_id: t for t in ALL_TYPES}
BY_DSL_NAME: dict[str, type[ContainerType]] = {t.__name__: t for t in ALL_TYPES}

# The two pseudo-containers at the ends of every flow.
START_PORTS = [Port("out", "flow", "out")]
END_PORTS = [Port("in", "flow", "in")]


def get_type(type_id: str) -> type[ContainerType]:
    try:
        return BY_TYPE_ID[type_id]
    except KeyError:
        raise ValueError(f"unknown container type {type_id!r}") from None


def json_schema() -> dict[str, Any]:
    """JSON Schema of every container config, for the canvas frontend."""
    return {
        t.type_id: {
            "dsl_name": t.__name__,
            "version": t.version,
            "role": t.role,
            "risk_class": t.risk_class,
            "code_fields": list(t.code_fields),
            "config": t.model_json_schema(),
        }
        for t in ALL_TYPES
    }
