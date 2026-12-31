"""Alibaba's Qwen Code (`qwen`), which also runs any model behind an OpenAI-compatible address. WRITTEN FROM ITS DOCUMENTATION
AND PUBLIC SOURCE, AND NEVER RUN: nobody here had it. Run scripts/check_engine.py before trusting it.

    https://qwenlm.github.io/qwen-code-docs/en/users/features/headless
    https://qwenlm.github.io/qwen-code-docs/en/users/features/hooks

It leaves out a project's hooks until somebody has approved them by hand, and its pages don't agree on whether --yolo is
enough. So the guard and the tool servers are not in the home: they are in a file of the body's own that the breath reads as
its system settings (QWEN_CODE_SYSTEM_SETTINGS_PATH), which need no approval and win over all others."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import stream
from .base import Can, Engine, Result, Turn


class Qwen(Engine):
    name = "qwen"
    cli = "Qwen Code"
    mind = "the model Qwen Code is set to"
    program = "qwen"
    processes = ("node",)
    can = Can(hears=False, checked="")
    minds: dict[str, str] = {}

    others_servers = True             # they are left out by name in its settings; the guard sees to it once more
    SIGNIN = re.compile(r"/auth\b|no auth|auth(entication)? (type|method)|not (logged|signed) in|invalid.{0,10}api.?key|unauthorized|\b401\b", re.I)
    CAP = re.compile(r"usage limit|rate.?limit|quota|too many requests|\b429\b", re.I)
    MISSING = re.compile(r"no saved session found", re.I)
    CREDENTIALS = Path.home() / ".qwen" / "settings.json"
    SIGN_IN = "qwen, and /auth in it"
    brew = "qwen-code"
    npm = "@qwen-code/qwen-code"
    account = "a Qwen account, or a key for any OpenAI-compatible API"
    page = "https://qwenlm.github.io/qwen-code-docs/en/users/quickstart"

    @classmethod
    def signed_in(cls, start: list[str]) -> bool | None:
        try:
            s = json.loads(cls.CREDENTIALS.read_text(encoding="utf-8"))
            return True if ((s.get("security") or {}).get("auth") or {}).get("selectedType") else None
        except (OSError, ValueError, AttributeError):
            return None

    @property
    def _settings(self) -> dict[str, Path]:
        return {who: self.cfg.state_dir / "qwen" / f"{who}.json" for who in ("agent", "clerk")}

    def files(self) -> dict[Path, object]:
        def on(script: str, **more) -> list:
            return [{"hooks": [{"type": "command", "command": self.cfg.python_bin, "args": [str(self.cfg.runtime / "hooks" / script)],
                                "timeout": 60, **more}]}]
        servers = self.tool_servers()["mcpServers"]
        return {
            self._settings["agent"]: {"hooks": {
                "PreToolUse": on("guard.py", onFailure="block"), "SessionStart": on("session_start.py"), "PreCompact": on("pre_compact.py")},
                "context": {"fileName": [self.boot_file]}, "mcpServers": servers, "mcp": {"allowed": list(servers)}},
            self._settings["clerk"]: {"hooks": {"PreToolUse": on("housekeeping_guard.py", onFailure="block")},
                                      "mcpServers": {}, "mcp": {"excluded": ["*", "channel_loop"]}},
        }

    def _go(self, t: Turn, cwd: Path, env: dict, who: str, *more: str) -> Result:
        """How hard it thinks is a setting of its own (/effort): it takes none for one run."""
        env["QWEN_CODE_SYSTEM_SETTINGS_PATH"] = str(self._settings[who])
        return stream.converse(self, [*self.start, "--output-format", "stream-json", "--yolo", "--exclude-tools", "exec",
                                      *(["--model", t.mind] if t.mind else []), *more],
                               t, env, opening=t.prompt.encode("utf-8"), cwd=cwd, stays_open=False)

    def turn(self, t: Turn) -> Result:
        return self._go(t, self.cfg.home, self.env(), "agent", "--session-id" if t.new else "--resume", t.session)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        env = self.env()
        env.pop("AGENT_BODY_BREATH", None)
        return self._go(Turn(prompt=f"{system}\n\n{prompt}", mind=mind, effort=effort, timeout=timeout), self.clerks_room, env, "clerk",
                        "--max-session-turns", str(max_turns))
