"""Errors raised by the graph core. Every problem carries a location the user can find."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Issue:
    where: str  # e.g. "containers.agent1.config", "edges[flow __start__.out->agent1.in]", "line 12"
    message: str
    line: int | None = None  # line in a Python graph file, when known

    def __str__(self) -> str:
        prefix = f"line {self.line}: " if self.line is not None else ""
        return f"{prefix}{self.where}: {self.message}"


class GraphError(Exception):
    """One or more problems in a graph. `issues` lists all of them."""

    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("\n".join(str(i) for i in issues))
