"""A tiny MCP server for tests (stdio)."""

import os

from mcp.server.mcpserver import MCPServer

app = MCPServer("echo")


@app.tool()
def shout(text: str) -> str:
    """Return the text in capitals."""
    return text.upper()


@app.tool()
def token() -> str:
    """Return the ECHO_TOKEN environment variable."""
    return os.environ.get("ECHO_TOKEN", "")


if __name__ == "__main__":
    app.run()
