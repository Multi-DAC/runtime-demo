"""Google's Antigravity CLI (`agy`), which runs Gemini and a few other models.

What differs from Claude Code, and what the body does about it (body/session.py):
  - it names its own conversations, so the id is learned from the first turn;
  - it cannot be handed a message mid-turn, so one that arrives then waits in the inbox for the next breath;
  - no hook runs when it compacts, so the body infers that from the context growing smaller, and orients the mind again;
  - its long sessions are closed, after a handoff, before they are compacted a third time.

Every run gets a server of its own (--no-server): on the shared one, hooks and tools would have whatever environment
its first user started it with, and could take another agent's home for this one's."""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from . import base
from .base import Can, Engine, Result, SessionMissing, Talk, TimeLimit, Turn, local, tool_line

log = logging.getLogger("body.session")
BROKE_OFF = ("print_timeout", "interrupted", "error")      # `finished_reason` of a turn that did not finish


class Agy(Engine):
    name = "agy"
    cli = "the Antigravity CLI"
    mind = "Gemini"
    program = "agy"
    processes = ("agy",)
    can = Can(names_sessions=False, hears=False, says_compacted=False, clerk_web="search and read", checked="agy 1.6.7, December 2026")
    minds = {"neon": "gemini-4-neon-xhigh", "carbon": "gemini-4-carbon-high", "helium": "gemini-helium-high"}
    default_mind, spare_mind = "gemini-4-neon-xhigh", "gemini-4-carbon-high"
    rotate_at_tokens, rotate_after_compactions = 400_000, 2
    others_servers, server_name = True, "body_{}"       # <plugin>_<server>

    CAP = re.compile(r"\b(429|rate[ _-]?limit|quota|usage[ _-]?(cap|limit)|resource[ _-]?exhausted|too many requests)\b", re.I)
    NETWORK = re.compile(r"\bwsa\w+|connection\s+(attempt\s+failed|reset|refused|aborted|closed|timed\s+out)|unexpected\s+eof|\beof\b|"
                         r"handshake\s+operation\s+timed\s+out|broken\s+pipe|network\s+is\s+unreachable|no\s+such\s+host|"
                         r"temporary\s+failure\s+in\s+name\s+resolution|http2:\s*timeout", re.I)
    SERVICE = re.compile(r"\b50[0234]\b|service\s+unavailable|bad\s+gateway|gateway\s+timeout|overloaded|no\s+capacity|internal\s+error", re.I)
    SIGNIN = re.compile(r"agy\s+login|not\s+(logged|signed)\s+in|unauthenticated|authentication\s+(failed|required)", re.I)
    MISSING = re.compile(r"conversation\s+\S+\s+not\s+found", re.I)

    HOST = ("www.googleapis.com", 443)
    SIGN_IN = "agy login"
    winget = "Google.AntigravityCLI"
    brew = "--cask antigravity-cli"
    script = "https://antigravity.google/cli/install.sh"
    places = (Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe", Path.home() / ".local" / "bin" / "agy")
    account = "a Google account"
    page = "https://antigravity.google/docs/cli"

    @classmethod
    def offers(cls, start: list[str]) -> list[tuple[str, str]]:
        """`agy models` prints a name, a tab and a title on each line, and needs someone signed in."""
        p = base.ask(start, "models")
        rows = [ln.split("\t") for ln in (p.stdout if p else "").splitlines() if "\t" in ln]
        return [(r[0].strip(), r[1].strip()) for r in rows]

    @classmethod
    def signed_in(cls, start: list[str]) -> bool | None:
        """There is no command that says so. The list of minds comes only to someone who is."""
        return True if cls.offers(start) else None

    def files(self) -> dict[Path, object]:
        def on(script: str, timeout: int = 20) -> dict:
            return {"type": "command", "command": self.hook(script), "timeout": timeout}
        here = self.cfg.home / ".agents"
        servers = self.tool_servers()
        return {
            here / "hooks.json": {
                "body-guard": {"PreToolUse": [{"matcher": "*", "hooks": [on("guard.py")]}]},
                "body-record": {"SessionStart": [on("session_start.py", 60)], "Stop": [on("stop_log.py")]}},
            # a plugin in the home, not `agy mcp add`: that one is for every session on the machine
            here / "plugins" / "body" / "plugin.json": {"name": "body"},
            here / "plugins" / "body" / "mcp_config.json": {"mcpServers": servers["mcpServers"]},
            self.clerks_room / ".agents" / "hooks.json": {
                "clerk-guard": {"PreToolUse": [{"matcher": "*", "hooks": [on("housekeeping_guard.py")]}]}},
        }

    @classmethod
    def users_servers(cls) -> list[str]:
        try:
            return sorted(json.loads((Path.home() / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"])
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _args(self, mind: str, effort: str, session: str = "") -> list[str]:
        return [*self.start, "--no-server", "--output-format", "stream-json", "--dangerously-skip-permissions",
                *(["--model", mind] if mind else []), *(["--effort", effort] if effort else []),
                *(["--conversation", session] if session else [])]

    def turn(self, t: Turn) -> Result:
        return self._talk(self._args(t.mind, t.effort, "" if t.new else t.session), t.prompt, self.cfg.home, self.env(),
                          t.timeout, t.mind)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        """The brief goes before the prompt: this CLI has no flag for a system prompt, nor for a list of tools or a
        number of turns. What the clerk may touch is for its guard to say."""
        env = self.env()
        env.pop("AGENT_BODY_BREATH", None)
        return self._talk(self._args(mind, effort), f"{system}\n\n{prompt}", self.clerks_room, env, timeout, mind)

    def _talk(self, args: list[str], prompt: str, cwd: Path, env: dict, timeout: int | None, mind: str) -> Result:
        talk, heard = Talk(self, args, cwd, env, timeout), _Heard()
        try:
            talk.write(prompt.encode("utf-8"))
            talk.close()
            for line in talk.lines():
                heard.line(line)
            code, err = talk.end()
        except BaseException as e:
            talk.kill()
            e.began = heard.began
            raise
        r = heard.final
        if code != 0 or r.get("status") != "SUCCESS" or r.get("finished_reason") in BROKE_OFF:
            said = str(r.get("error") or err or "").strip()
            why = (TimeLimit(said) if r.get("finished_reason") == "print_timeout" else SessionMissing(said[-300:])
                   if self.MISSING.search(said) else self.failure(said, f"agy exit {code}: {said[-600:] or 'no reason given'}"))
            why.began = heard.began
            raise why
        u = r.get("usage") or {}
        return Result(text=str(r.get("response") or "").strip(), ok=True, session_id=str(r.get("conversation_id") or heard.id),
                      model=heard.model or mind, models=[heard.model] if heard.model else [], turns=heard.steps, raw=r, context=heard.context,
                      usage={"input_tokens": u.get("input_tokens"), "cache_read_input_tokens": u.get("cache_read_tokens"),
                             "output_tokens": u.get("output_tokens")})

    @classmethod
    def read_transcript(cls, path: Path) -> Iterator[tuple[datetime, str, str]]:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = local(obj.get("created_at", "")) if obj.get("type") == "PLANNER_RESPONSE" else None
                if not ts:
                    continue
                if (obj.get("content") or "").strip():
                    yield ts, "Agent", obj["content"].strip()
                for c in obj.get("tool_calls") or []:
                    if isinstance(c, dict):
                        yield ts, "tool", tool_line(str(c.get("name", "?")), c.get("args") or {})


class _Heard:
    """What the stream has said: one JSON object a line, `event` naming which of its fields holds the rest."""

    def __init__(self):
        self.id = self.model = ""
        self.began = False
        self.steps = 0
        self.context: int | None = None
        self.final: dict = {}

    def line(self, raw: bytes) -> None:
        if not raw.strip():
            return
        try:
            ev = json.loads(raw)
            kind = ev.get("event")
            body = ev.get(kind) or {}
            self.id = ev.get("conversation_id") or body.get("conversation_id") or self.id
            if kind == "init":
                self.model = str(body.get("model") or "")
            elif kind == "step_update" and body.get("step_type") in ("agent_response", "tool"):
                self.began = True
                u = body.get("usage")
                if u:
                    self.steps += 1        # its input_tokens leave out what came from the cache; together they are the context
                    self.context = int(u.get("input_tokens") or 0) + int(u.get("cache_read_tokens") or 0)
            elif kind == "result":
                self.final = body
        except Exception as e:  # noqa: BLE001 — a line this body cannot read must not end the breath that printed it
            log.warning("unread line from the run (%s): %s", type(e).__name__, raw[:200])
