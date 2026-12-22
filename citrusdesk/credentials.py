"""Secrets live in Windows Credential Manager (through `keyring`), named, never in a graph.

A graph names a credential (`credential: "github"`); the value is read only when a
container needs it, and every read is written to the audit log by name.
"""

from __future__ import annotations

import keyring

from citrusdesk.graph.schema import GraphDoc

SERVICE = "tangerine"  # the app's first name; a new one would lose the secrets that are already saved


class MissingCredential(Exception):
    pass


def get(name: str) -> str:
    value = keyring.get_password(SERVICE, name)
    if value is None:
        raise MissingCredential(f"credential {name!r} is not saved; run: citrusdesk credential set {name}")
    return value


def set(name: str, value: str) -> None:  # noqa: A001 - mirrors keyring's naming
    keyring.set_password(SERVICE, name, value)


def delete(name: str) -> None:
    keyring.delete_password(SERVICE, name)


def referenced(doc: GraphDoc) -> list[str]:
    names = {c.config["credential"] for c in doc.containers if c.config.get("credential")}
    return sorted(names)


def missing(doc: GraphDoc) -> list[str]:
    return [n for n in referenced(doc) if keyring.get_password(SERVICE, n) is None]
