"""The run state: one dict shared by every node.

Keys:
- `messages`           the shared chat, merged with `add_messages`
- `{container}__{port}` one key per data output port. Container IDs never contain
                        `__`, so these can't clash with each other or with the keys below.
- `__run_input__`      the text the run was started with
- `__outputs__`        values shown by Output Viewers, merged per container
- `{container}__route` internal: the branch a Router, Loop or Human Approval chose
- `{container}__count` internal: how many times a Loop has run its body

Every key that more than one node can write in the same step has a reducer, so
parallel branches never fail with "can receive only one value per step".
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

RUN_INPUT = "__run_input__"
OUTPUTS = "__outputs__"


def key(container: str, port: str) -> str:
    return f"{container}__{port}"


def merge_dicts(old: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any]:
    return {**(old or {}), **(new or {})}


def last_value(old: Any, new: Any) -> Any:
    """For keys that several parallel nodes may write: keep the newest value."""
    return new


def state_schema(keys: list[str]) -> type:
    fields: dict[str, Any] = {
        "messages": Annotated[list[AnyMessage], add_messages],
        RUN_INPUT: str,
        OUTPUTS: Annotated[dict[str, Any], merge_dicts],
    }
    for k in keys:
        fields[k] = Annotated[Any, last_value]
    return TypedDict("CitrusDeskState", fields, total=False)  # type: ignore[operator]
