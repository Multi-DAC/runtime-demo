"""xAI's Grok Build (`grok --prompt-file`). WRITTEN FROM ITS DOCUMENTATION AND PUBLIC SOURCE, AND NEVER RUN: nobody here had it.
Run scripts/check_engine.py before trusting it.

    https://github.com/xai-org/grok-build    its user guide: 14-headless-mode, 10-hooks, 07-mcp-servers, 17-sessions

Its hooks fail open: one that crashes or takes too long lets the call through. The guard is therefore started by a small file
of its own (guard.cmd below; elsewhere the shell does it) that makes a refusal of every failure, and has a minute instead of five seconds."""
from __future__ import annotations

import json
import re
import tomllib
import uuid
from pathlib import Path

from . import base, stream
from ..machine import WINDOWS, exe
from .base import Can, Engine, Result, Turn


class Grok(Engine):
    name = "grok"
    cli = "Grok Build"
    mind = "xAI"
    program = "grok"
    processes = ("grok",)
    can = Can(hears=False, says_compacted=False, checked="")      # it has a hook for it, but no way to say anything to the mind there
    minds: dict[str, str] = {}

    others_servers = True             # ~/.grok/config.toml counts in every folder
    SIGNIN = re.compile(r"grok login|not (logged|signed) in|unauthori[sz]ed|authentication|XAI_API_KEY|\b401\b", re.I)
    CAP = re.compile(r"usage limit|rate.?limit|quota|too many requests|credits|\b429\b", re.I)
    MISSING = re.compile(r"(session|conversation) .*(not found|does not exist)|no (such )?session", re.I)
    HOST = ("api.x.ai", 443)
    CREDENTIALS = Path.home() / ".grok" / "auth.json"
    SIGN_IN = "grok login"
    winget = "xAI.GrokBuild"
    brew = "--cask grok-build"
    script = "https://x.ai/cli/install.sh"
    places = (Path.home() / ".grok" / "bin" / exe("grok"),)
    account = "an xAI account with Grok, or an xAI API key (XAI_API_KEY)"
    page = "https://docs.x.ai/build/overview"

    @classmethod
    def signed_in(cls, start: list[str]) -> bool | None:
        """There is no command that says so; the file is there once someone has signed in."""
        return True if cls.CREDENTIALS.is_file() else None

    @classmethod
    def offers(cls, start: list[str]) -> list[tuple[str, str]]:
        p = base.ask(start, "models")
        names = re.findall(r"(?<![\w.-])grok-[a-z0-9][\w.-]*", p.stdout if p else "")
        return [(n, "") for n in dict.fromkeys(names)]

    @classmethod
    def users_servers(cls) -> list[str]:
        try:
            return sorted(tomllib.loads((Path.home() / ".grok" / "config.toml").read_text(encoding="utf-8")).get("mcp_servers") or {})
        except (OSError, ValueError, AttributeError):
            return []

    def files(self) -> dict[Path, object]:
        def guard(script: str) -> dict[str, object]:
            if not WINDOWS:            # it gives a command line to sh
                return {"agent-body.json": {"hooks": {"PreToolUse": [
                    {"hooks": [{"type": "command", "command": f"{self.hook(script)} || exit 2", "timeout": 60}]}]}}}
            # chcp: a profile's name may hold letters that cmd would misread
            run = f'@chcp 65001 >nul\r\n@"{self.cfg.python_bin}" "{self.cfg.runtime / "hooks" / script}"\r\n@if errorlevel 1 exit /b 2\r\n@exit /b 0\r\n'
            return {"guard.cmd": run, "agent-body.json": {"hooks": {"PreToolUse": [
                {"hooks": [{"type": "command", "command": "guard.cmd", "timeout": 60}]}]}}}
        toml = []
        for name, s in self.tool_servers()["mcpServers"].items():
            env = ", ".join(f"{k} = {json.dumps(v)}" for k, v in (s.get("env") or {}).items())
            toml += [f"[mcp_servers.{name}]", f"command = {json.dumps(s['command'])}", f"args = {json.dumps(s.get('args') or [])}",
                     f"env = {{ {env} }}", ""]
        return {**{self.cfg.home / ".grok" / "hooks" / n: c for n, c in guard("guard.py").items()},
                self.cfg.home / ".grok" / "config.toml": "\n".join(toml),
                **{self.clerks_room / ".grok" / "hooks" / n: c for n, c in guard("housekeeping_guard.py").items()}}

    def _go(self, t: Turn, cwd: Path, env: dict, *more: str) -> Result:
        # else it leaves out what lies in the folder, the guard among it, until somebody has said yes to the folder by hand;
        # and it would also run the hooks and servers that Claude Code and Cursor have in the user's settings
        env.update({"GROK_FOLDER_TRUST": "0", **{f"GROK_{who}_{what}_ENABLED": "false" for who in ("CLAUDE", "CURSOR") for what in ("HOOKS", "MCPS")}})
        asked = self.cfg.state_dir / f"asked-{uuid.uuid4().hex}.txt"
        asked.write_text(t.prompt, encoding="utf-8")           # it doesn't read its stdin
        try:
            return stream.converse(self, [
                *self.start, "--prompt-file", str(asked), "--output-format", "streaming-messages-json", "--always-approve", "--no-auto-update",
                "--cwd", str(cwd), *(["-m", t.mind] if t.mind else []), *(["--effort", t.effort] if t.effort else []), *more],
                t, env, opening=b"", cwd=cwd, stays_open=False)
        finally:
            asked.unlink(missing_ok=True)

    def turn(self, t: Turn) -> Result:
        return self._go(t, self.cfg.home, self.env(), "--session-id" if t.new else "--resume", t.session)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        env = self.env()
        env.pop("AGENT_BODY_BREATH", None)
        return self._go(Turn(prompt=f"{system}\n\n{prompt}", mind=mind, effort=effort, timeout=timeout), self.clerks_room, env,
                        "--tools", "read_file,grep,list_dir,search_replace", "--max-turns", str(max_turns))
