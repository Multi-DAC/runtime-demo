"""The one tool server that a session in a room of its own may have (body/side.py): commands, run where they can reach nothing but the room."""
from __future__ import annotations

import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[0] = str(RUNTIME)            # in place of this folder

from mcp.server.fastmcp import FastMCP  # noqa: E402

from body import paths, sandbox  # noqa: E402

MOST_S = 1800
mcp = FastMCP("room")


@mcp.tool()
def run(command: str, timeout_s: int = 300) -> str:
    """Run a command with sh. It starts in the room's folder, which it finds as the current one: use relative paths. It has no network, and sees nothing of this computer but that
    folder and the system's own programs. Nothing carries over from one command to the next but the files."""
    code, said = sandbox.run(paths.home(), command, max(1, min(int(timeout_s), MOST_S)))
    return f"exit {code}\n{said}"


if __name__ == "__main__":
    mcp.run()
