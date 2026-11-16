"""Talk to the MCP server over stdio the way Claude Code does: list tools, call two of them."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


async def main() -> int:
    params = StdioServerParameters(
        command=str(RUNTIME / ".venv" / "Scripts" / "python.exe"),
        args=[str(RUNTIME / "memory_mcp" / "server.py")],
        env={**os.environ, "PYTHONUTF8": "1", "AGENT_HOME": os.environ.get("AGENT_HOME", r"C:\Users\user\agent")},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("tools:", [t.name for t in tools.tools])
            r = await session.call_tool("search_memory", {"query": "harbor opened", "k": 3})
            print("search_memory ->", r.content[0].text[:400])
            r = await session.call_tool("timeline", {"start": "2026-09-01", "end": "2026-09-04"})
            print("timeline ->", r.content[0].text[:300])
            r = await session.call_tool("body_status", {})
            print("body_status ->", r.content[0].text[:400])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
