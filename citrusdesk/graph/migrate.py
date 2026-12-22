"""Migrations between graph schema versions.

Each entry upgrades a document from one schema string to the next. Container
configs migrate separately, through `ContainerType.migrate` (see registry.py).
There is only `citrusdesk.graph/v1` today; this is the hook for later versions.
"""

from collections.abc import Callable
from typing import Any

from citrusdesk.graph.errors import GraphError, Issue
from citrusdesk.graph.schema import SCHEMA

# "citrusdesk.graph/v1": upgrade_v1_to_v2, ...
MIGRATIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    seen = set()
    while (schema := data.get("schema")) != SCHEMA:
        if schema not in MIGRATIONS or schema in seen:
            raise GraphError([Issue("schema", f"unknown graph schema {schema!r}; expected {SCHEMA!r}")])
        seen.add(schema)
        data = MIGRATIONS[schema](data)
    return data
