"""CitrusDesk: a personal sandbox for agent workflows and RoE safety research."""

import os as _os

__version__ = "0.0.1"

# LangGraph reads this once, when it is first imported, so it is set here, before any
# part of CitrusDesk can import LangGraph. Checkpoints then load only known types.
_os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"

# LangChain uploads every run to LangSmith if one of these is "true" in the user's environment.
# CitrusDesk sends no run data anywhere, so tracing is off here too.
for _name in ("LANGSMITH_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
    _os.environ[_name] = "false"
