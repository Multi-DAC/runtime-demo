"""GitHub's Copilot CLI (`copilot`), which offers models of several makers under one subscription. WRITTEN FROM ITS
DOCUMENTATION AND NEVER RUN: nobody here had it. Run scripts/check_engine.py before trusting it.

    https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
    https://docs.github.com/en/copilot/reference/hooks-reference

What its JSON output looks like isn't documented, so its plain text is taken: the reply, and nothing about tokens or which
mind wrote it. A hook of it that crashes refuses the call; one that takes too long lets it through."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .base import Can, Engine, Result, SessionMissing, Turn, run_once


class Copilot(Engine):
    name = "copilot"
    cli = "the Copilot CLI"
    mind = "GitHub Copilot"
    program = "copilot"
    processes = ("copilot",)
    can = Can(hears=False, hook_speaks=False, checked="")
    minds: dict[str, str] = {}

    others_servers = True             # ~/.copilot/mcp-config.json counts in every folder; they are switched off by name below
    SIGNIN = re.compile(r"copilot login|/login|not (logged|signed) in|no authentication|unauthorized|bad credentials|\b401\b", re.I)
    CAP = re.compile(r"premium request|usage limit|rate.?limit|quota|too many requests|\b429\b", re.I)
    HOST = ("api.githubcopilot.com", 443)
    SIGN_IN = "copilot login"
    winget = "GitHub.Copilot"
    brew = "--cask copilot-cli"
    script = "https://gh.io/copilot-install"
    account = "a GitHub account with Copilot"
    page = "https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli"

    @staticmethod
    def _own() -> Path:
        return Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")

    @classmethod
    def users_servers(cls) -> list[str]:
        try:
            return sorted(json.loads((cls._own() / "mcp-config.json").read_text(encoding="utf-8")).get("mcpServers") or {})
        except (OSError, ValueError, AttributeError):
            return []

    @property
    def _servers(self) -> Path:
        return self.cfg.state_dir / "copilot-mcp.json"

    def files(self) -> dict[Path, object]:
        def on(script: str) -> list:       # the names of the events in this form also choose the form of what the hook is sent
            return [{"type": "command", "exec": self.cfg.python_bin, "args": [str(self.cfg.runtime / "hooks" / script)], "timeoutSec": 60}]
        return {
            self.cfg.home / ".github" / "hooks" / "agent-body.json": {"version": 1, "hooks": {
                "PreToolUse": on("guard.py"), "PreCompact": on("pre_compact.py")}},
            self.clerks_room / ".github" / "hooks" / "agent-body.json": {"version": 1, "hooks": {"PreToolUse": on("housekeeping_guard.py")}},
            self._servers: {"mcpServers": {n: {"type": "local", "tools": ["*"], **s} for n, s in self.tool_servers()["mcpServers"].items()}},
        }

    def _go(self, t: Turn, cwd: Path, env: dict, *more: str) -> Result:
        # "true" and no other word for yes: it is also what makes it read the hooks in the folder, the guard among them.
        # The flag for that can't be used together with a session's id
        env.update(COPILOT_ALLOW_ALL="true", GITHUB_COPILOT_PROMPT_MODE_REPO_HOOKS="true")
        off = [w for s in self.users_servers() if self.foreign(s) for w in ("--disable-mcp-server", s)]
        p = run_once([*self.start, "--silent", "--allow-all", "--no-ask-user", "--no-auto-update", "--disable-builtin-mcps", *off,
                      "--excluded-tools=run_program", *([f"--model={t.mind}"] if t.mind else []), *([f"--effort={t.effort}"] if t.effort else []),
                      *more], engine=self, prompt=t.prompt, cwd=cwd, env=env, timeout=t.timeout)
        text, err = p.stdout.decode("utf-8", "replace").strip(), p.stderr.decode("utf-8", "replace")
        if p.returncode != 0:
            why = self.lost(err) or self.failure(err or text[-600:], f"copilot exit {p.returncode}: {(err or text).strip()[-600:] or 'no reason given'}")
            why.began = bool(text)
            raise why
        return Result(text=text, ok=True, session_id=t.session, model=t.mind)

    def turn(self, t: Turn) -> Result:
        if not t.new and not (self._own() / "session-state" / t.session).exists():
            raise SessionMissing(f"session {t.session} not found")         # it would open a new one and say nothing
        return self._go(t, self.cfg.home, self.env(), "--session-id", t.session, f"--additional-mcp-config=@{self._servers}")

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        """No limit on its steps: it has a setting only for the run that goes on by itself."""
        env = self.env()
        env.pop("AGENT_BODY_BREATH", None)
        return self._go(Turn(prompt=f"{system}\n\n{prompt}", mind=mind, effort=effort, timeout=timeout), self.clerks_room, env,
                        "--no-custom-instructions")
