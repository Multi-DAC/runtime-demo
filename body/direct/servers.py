"""The tool servers of config/mcp.json, for a mind that has no CLI to start them."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import timedelta
from pathlib import Path

from .tools import Refused, shortened

START_S = 60                     # a server that isn't up by then is left out
CALL_S = 2100                    # longer than any tool of the runtime's own lets its work take, or its answer would be lost
SAYS = 60_000


class _Server:
    """One server, in a task of its own: its connection has to be opened and closed by the same task."""

    def __init__(self, name: str, spec: dict, env: dict[str, str], cwd: Path, log):
        self.name, self.spec, self.env, self.cwd, self.log = name, spec, env, cwd, log
        self.session, self.tools, self.why = None, [], ""
        self.ready, self.enough = asyncio.Event(), asyncio.Event()
        self.task = asyncio.create_task(self._live())

    async def _live(self) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        how = StdioServerParameters(command=self.spec["command"], args=self.spec.get("args") or [], cwd=str(self.cwd),
                                    env={**self.env, **(self.spec.get("env") or {})})
        try:
            async with stdio_client(how, errlog=self.log) as (r, w), ClientSession(r, w) as s:
                await s.initialize()
                more = None
                while True:
                    page = await s.list_tools(more)
                    self.tools += page.tools
                    more = page.nextCursor
                    if not more:
                        break
                self.session = s
                self.ready.set()
                await self.enough.wait()
        except BaseException as e:  # noqa: BLE001 — a server that fails must not end the breath
            while isinstance(e, BaseExceptionGroup) and e.exceptions:
                e = e.exceptions[0]
            self.why = f"{type(e).__name__}: {e}"[:300]
            if isinstance(e, asyncio.CancelledError):
                raise
        finally:
            self.session = None
            self.ready.set()


class Servers:
    def __init__(self):
        self.all: dict[str, _Server] = {}
        self.behind: dict[str, tuple[str, str]] = {}        # the name a mind calls -> (server, its own name for the tool)

    async def start(self, specs: dict[str, dict], env: dict[str, str], cwd: Path, log) -> dict[str, str]:
        """{name: why} of those that did not start."""
        self.all = {n: _Server(n, s, env, cwd, log) for n, s in specs.items()}
        await asyncio.wait([asyncio.create_task(s.ready.wait()) for s in self.all.values()] or [asyncio.create_task(asyncio.sleep(0))],
                           timeout=START_S)
        return {n: s.why or f"not up after {START_S}s" for n, s in self.all.items() if s.session is None}

    def specs(self) -> list[dict]:
        out = []
        for name, s in self.all.items():
            for t in s.tools if s.session else []:
                called = re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp__{name}__{t.name}")[:64]
                self.behind[called] = (name, t.name)
                out.append({"name": called, "description": t.description or t.name, "schema": plain(t.inputSchema)})
        return out

    async def call(self, called: str, args: dict) -> str:
        server, tool = self.behind.get(called) or (called.split("__")[1], "")
        s = self.all.get(server)
        if s is None or s.session is None or not tool:
            raise Refused(f"{called} is not there now" + (f": the tool server {server} is not running ({s.why})" if s and s.why else ""))
        r = await s.session.call_tool(tool, args, read_timeout_seconds=timedelta(seconds=CALL_S))
        said = "\n".join(c.text if c.type == "text" else f"({c.type}, which can't be shown here)" for c in r.content)
        if not said and getattr(r, "structuredContent", None):
            said = json.dumps(r.structuredContent, ensure_ascii=False)
        if r.isError:
            raise Refused(shortened(said, SAYS) or "it failed and gave no reason")
        return shortened(said, SAYS) or "(it said nothing)"

    async def stop(self) -> None:
        for s in self.all.values():
            s.enough.set()
        tasks = [s.task for s in self.all.values()]
        if tasks:
            _, slow = await asyncio.wait(tasks, timeout=8)
            for t in slow:
                t.cancel()


def plain(schema: dict) -> dict:
    """The part of a schema that every maker's API reads. "This or nothing" becomes "this": what is optional isn't in
    `required` anyway."""
    def of(s):
        if not isinstance(s, dict):
            return s
        kinds = [k for k in s.get("anyOf") or [] if k != {"type": "null"}]
        if "anyOf" in s and len(kinds) == 1:
            s = {**{k: v for k, v in s.items() if k != "anyOf"}, **kinds[0]}
        out = {}
        for k, v in s.items():
            if k == "properties":
                out[k] = {n: of(p) for n, p in v.items()}
            elif k == "anyOf":
                out[k] = [of(p) for p in v]
            elif k == "items":
                out[k] = of(v)
            elif k != "title" and not (k == "default" and v is None):
                out[k] = v
        return out
    return {"type": "object", "properties": {}, **of(schema or {})}
