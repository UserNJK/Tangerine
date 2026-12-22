"""Drift check: has the graph changed since a Python file was exported?

Export writes `GENERATED_FROM = "<hash of the graph JSON>"` into the file. Before an
import replaces a graph, compare that hash with the graph as it is now. If they
differ, the graph was edited (for example on the canvas) after the export, and the
import would overwrite those edits, so warn first.
"""

from dataclasses import dataclass

from citrusdesk.graph.schema import GraphDoc, graph_hash


@dataclass(frozen=True)
class Drift:
    drifted: bool
    message: str


def check_drift(generated_from: str | None, current: GraphDoc | None) -> Drift:
    if current is None:
        return Drift(False, "no existing graph; nothing to overwrite")
    now = graph_hash(current)
    if generated_from is None:
        return Drift(True, "the Python file has no GENERATED_FROM line, so it may not come from this graph; "
                           "importing replaces the graph")
    if generated_from != now:
        return Drift(True, f"the graph changed since this file was exported (file: {generated_from}, graph now: {now}); "
                           "importing would overwrite those changes")
    return Drift(False, "the graph is unchanged since export")
