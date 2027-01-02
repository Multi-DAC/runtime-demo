"""No CLI: the body's own loop (body/direct/) asks a model's API, or a server on this machine, and does what it answers.

Everything a CLI would bring is in body/direct/, about a thousand lines, and it brings less: no subagents, no search of the
web, no pictures. What it doesn't need is a program that somebody else updates, and any model that can call tools will do."""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

from .. import paths
from ..direct import providers
from ..machine import WINDOWS
from . import stream
from .base import RUNTIME, Can, Engine, Result, Turn


class _Set:
    """An attribute of the class that depends on which provider is set."""

    def __init__(self, of: Callable[[providers.Provider], object], otherwise: object):
        self.of, self.otherwise = of, otherwise

    def __get__(self, obj, cls=None):
        p = providers.active()
        return self.of(p) if p else self.otherwise


def _host(p: providers.Provider) -> tuple[str, int] | None:
    m = re.match(r"(https?)://([^/:]+)(?::(\d+))?", providers.url(p))
    return (m.group(2), int(m.group(3) or (443 if m.group(1) == "https" else 80))) if m else None


class Direct(Engine):
    name = "direct"
    cli = "the standalone engine"
    mind = _Set(lambda p: p.title, "a model's API")
    can = Can(clerk_servers=True, clerk_web="read pages of", checked="")
    minds: dict[str, str] = {}                 # which there are depends on the provider: AGENT_SELF_MODEL has to be set

    # the loop says itself what kind of failure it was, and begins with it
    CAP = re.compile(r"\Acap:")
    NETWORK = re.compile(r"\Anetwork:")
    SERVICE = re.compile(r"\Aservice:")
    SIGNIN = re.compile(r"\Asignin:")
    MISSING = re.compile(r"\Amissing:")
    IN_USE = re.compile(r"\Ainuse:")
    HOST = _Set(_host, None)
    CREDENTIALS = paths.with_keys()[-1]
    SIGN_IN = "setup.cmd --key" if WINDOWS else "sh setup.sh --key"
    account = "an API key, or a model server on this machine"
    page = "docs/ENGINES.md"

    @classmethod
    def signed_in(cls, start: list[str]) -> bool | None:
        import httpx
        p = providers.active()
        if p is None:
            return False
        try:
            providers.minds(p, providers.url(p), providers.key(p), paths.get("AGENT_API_WIRE"))
            return True
        except httpx.HTTPStatusError as e:
            return False if e.response.status_code in (401, 403) else None
        except (httpx.HTTPError, ValueError):
            return None

    @classmethod
    def offers(cls, start: list[str]) -> list[tuple[str, str]]:
        import httpx
        p = providers.active()
        try:
            return [(m.id, m.title) for m in providers.minds(p, providers.url(p), providers.key(p), paths.get("AGENT_API_WIRE"))] if p else []
        except (httpx.HTTPError, ValueError):
            return []

    def todo(self) -> list[str]:
        p, out = providers.active(), []
        if p is None:
            return [f"AGENT_API_PROVIDER is not one of {', '.join(providers.ALL)}: run scripts/setup.py"]
        if not providers.url(p):
            out.append("AGENT_API_URL is not set: the address of the server, up to and with its /v1")
        if not (p.local or p.name == "custom" or providers.key(p)):
            out.append(f"there is no key for {p.title}: run scripts/setup.py --key, or set {p.key_env}")
        if not self.cfg.self_model:
            out.append("AGENT_SELF_MODEL is not set: which model it is to run")
        return out

    # ---------------------------------------------------------------- turns
    def _go(self, t: Turn, cwd: Path, env: dict, stays_open: bool, **more) -> Result:
        head = {"session": t.session or str(uuid.uuid4()), "new": t.new, "mind": t.mind, "effort": t.effort, "home": str(self.cfg.home),
                "cwd": str(cwd), "state": str(self.cfg.state_dir), "shorten_at": self.cfg.autocompact, **more}
        first = (json.dumps(head) + "\n").encode("utf-8") + stream.user_line(t.prompt, str(uuid.uuid4()))
        return stream.converse(self, [self.cfg.python_bin, str(RUNTIME / "body" / "direct" / "loop.py")], t, env, opening=first, cwd=cwd,
                               stays_open=stays_open)

    def turn(self, t: Turn) -> Result:
        return self._go(t, self.cfg.home, self.env(), self.cfg.stream, servers=self.tool_servers()["mcpServers"],
                        boot_file=self.boot_file, skills=self.skills_dir)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int, servers: dict | None = None) -> Result:
        env = self.env()
        env.pop("AGENT_BODY_BREATH", None)
        return self._go(Turn(prompt=prompt, mind=mind, effort=effort, timeout=timeout), self.clerks_room, env, False,
                        clerk=system, only=[x.strip() for x in tools.split(",")], max_turns=max_turns, servers=servers or {})

    # ---------------------------------------------------------------- what it keeps
    @classmethod
    def transcript_dir(cls, home: Path) -> Path | None:
        return paths.state() / "direct-sessions"

    @classmethod
    def read_transcript(cls, path: Path) -> Iterator[tuple[datetime, str, str]]:
        return stream.read_transcript(path)
