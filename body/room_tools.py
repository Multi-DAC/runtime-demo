"""The one tool server that a session in a room of its own may have (body/side.py): commands, run where they can reach nothing but the room."""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[0] = str(RUNTIME)            # in place of this folder

from mcp.server.fastmcp import FastMCP  # noqa: E402

from body import paths, procs, sandbox  # noqa: E402

MOST_S = 1800
mcp = FastMCP("room")


@mcp.tool()
async def run(command: str, timeout_s: int = 300) -> str:
    """Run a command with sh. It starts in the room's folder, which it finds as the current one: use relative paths. It has no network, and sees nothing of this computer but that
    folder and the system's own programs. Nothing carries over from one command to the next but the files. For a temporary file name the place: mktemp "${TMPDIR:-/tmp}/x.XXXXXX"."""
    code, said = await asyncio.to_thread(sandbox.run, paths.home(), command, max(1, min(int(timeout_s), MOST_S)))
    return f"exit {code}\n{said}"


def _with_the_session(keeper: int) -> None:
    """End, with the command that runs, as soon as one of those is gone for whom it runs: the session, and all up to its keeper."""
    chain = [pid for pid, _ in procs.ancestors()]
    chain = chain[1:chain.index(keeper) + 1] if keeper in chain else [*chain[1:2], *([keeper] if keeper else [])]          # not among them: it may be gone already
    chain = [(pid, procs.created(pid)) for pid in chain]
    while all(procs.running(pid, born) for pid, born in chain):
        time.sleep(1)
    sandbox.clear(sandbox.found(), paths.home())
    for pid in [pid for pid, (parent, _) in procs.snapshot().items() if parent == os.getpid()]:
        procs.end_tree(pid)
    os._exit(1)


if __name__ == "__main__":
    threading.Thread(target=_with_the_session, args=(int(sys.argv[1]) if sys.argv[1:2] and sys.argv[1].isdigit() else 0,), daemon=True).start()
    mcp.run()
