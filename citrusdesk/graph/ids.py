"""ID rules.

Container IDs and port names are Python identifiers. They may not contain "__",
because state keys are built as "{container}__{port}" and must never clash.
"__start__" and "__end__" are reserved (LangGraph's START and END values).
"""

import keyword

START = "__start__"
END = "__end__"
RESERVED = frozenset({START, END})


def id_problem(value: object, what: str = "ID") -> str | None:
    """Return why `value` is not a valid container ID or port name, or None if it is."""
    if not isinstance(value, str) or not value.isidentifier() or not value.isascii():
        return f"{what} {value!r} must be an ASCII Python identifier"
    if keyword.iskeyword(value) or keyword.issoftkeyword(value):
        return f"{what} {value!r} is a Python keyword"
    if "__" in value:
        return f"{what} {value!r} may not contain '__'"
    return None


def edge_id(kind: str, src: str, src_port: str, dst: str, dst_port: str) -> str:
    """Edges have no stored ID; this one is computed from their ends."""
    return f"{kind} {src}.{src_port}->{dst}.{dst_port}"
