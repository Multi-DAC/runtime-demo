"""OpenAI's Codex CLI (`codex exec`). WRITTEN FROM ITS DOCUMENTATION AND NEVER RUN: nobody here had it.

It is here to show how little a new engine needs, and as a start for someone who has the program. What the pages say
is in the code; what they do not say is marked "not documented". Run scripts/check_engine.py --live before trusting it.

    https://learn.chatgpt.com/docs/non-interactive-mode    exec, --json, resume, sandbox flags
    https://learn.chatgpt.com/docs/hooks                   .codex/hooks.json, exit code 2, SessionStart, PreCompact
    https://learn.chatgpt.com/docs/agent-configuration/agents-md    AGENTS.md"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from . import base
from .base import Can, Engine, Result, Talk, Turn

log = logging.getLogger("body.session")


class Codex(Engine):
    name = "codex"
    cli = "the Codex CLI"
    mind = "OpenAI"
    program = "codex"
    processes = ("codex",)
    can = Can(names_sessions=False, hears=False, clerk_files=False, checked="")
    minds = {}                      # its models are not named here: "" lets the CLI choose; set AGENT_SELF_MODEL to choose one

    others_servers = True           # ~/.codex/config.toml counts in every folder

    # the wording of its limits and sign-in errors is not documented; these are the words such errors usually use
    CAP = re.compile(r"usage limit|rate limit|quota|too many requests|\b429\b", re.I)
    SIGNIN = re.compile(r"codex login|not logged in|unauthorized|\b401\b", re.I)
    HOST = ("api.openai.com", 443)
    CREDENTIALS = Path.home() / ".codex" / "auth.json"
    SIGN_IN = "codex login"
    winget = "OpenAI.Codex"
    brew = "--cask codex"
    script = "https://chatgpt.com/codex/install.sh"
    account = "a ChatGPT plan, or an OpenAI API key"
    page = "https://learn.chatgpt.com/docs/codex/cli"

    @classmethod
    def signed_in(cls, start: list[str]) -> bool | None:
        p = base.ask(start, "login", "status")
        return p.returncode == 0 if p else None

    @classmethod
    def offers(cls, start: list[str]) -> list[tuple[str, str]]:
        """`codex debug models` is called experimental, so whatever it prints is read with care."""
        p = base.ask(start, "debug", "models")
        try:
            rows = json.loads(p.stdout) if p else []
            rows = rows.get("models") or rows.get("data") or [] if isinstance(rows, dict) else rows
            return [(str(r.get("slug") or r["id"]), str(r.get("display_name") or "")) for r in rows]
        except (ValueError, KeyError, TypeError, AttributeError):
            return []

    def files(self) -> dict[Path, object]:
        def on(script: str, timeout: int = 20, **more) -> list:
            return [{**more, "hooks": [{"type": "command", "command": self.hook(script), "timeout": timeout}]}]
        toml = []
        for name, s in self.tool_servers()["mcpServers"].items():
            toml += [f"[mcp_servers.{name}]", f"command = {json.dumps(s['command'])}", f"args = {json.dumps(s.get('args') or [])}"]
            if s.get("env"):
                toml += [f"[mcp_servers.{name}.env]", *(f"{k} = {json.dumps(v)}" for k, v in s["env"].items())]
            toml.append("")
        return {
            self.cfg.home / ".codex" / "hooks.json": {"hooks": {
                "SessionStart": [{"hooks": [{"type": "command", "command": self.hook("session_start.py"), "timeout": 60,
                                             "additionalContextLimit": 20000}]}],       # it keeps about 2,500 tokens otherwise
                "PreCompact": on("pre_compact.py"), "UserPromptSubmit": on("prompt_log.py"),
                "PreToolUse": on("guard.py", matcher=".*")}},
            self.cfg.home / ".codex" / "config.toml": "\n".join(toml),
            self.clerks_room / ".codex" / "hooks.json": {"hooks": {"PreToolUse": on("housekeeping_guard.py", matcher=".*")}},
        }

    def _args(self, cwd: Path, mind: str, effort: str, session: str = "") -> list[str]:
        """Folder and sandbox flags go before `resume`. That --json and -m also work with `resume` is not documented."""
        return [*self.start, "exec", "--json", "--skip-git-repo-check", "--trust",
                "--dangerously-bypass-approvals-and-sandbox",      # as on the other engines: the guard is the limit, not prompts
                "--dangerously-bypass-hook-trust",                 # else a hook nobody approved by hand is left out in silence
                "-C", str(cwd), *(["-m", mind] if mind else []),
                *(["-c", f"model_reasoning_effort={json.dumps(effort)}"] if effort else []),
                *(["resume", session] if session else []), "-"]

    def turn(self, t: Turn) -> Result:
        return self._talk(self._args(self.cfg.home, t.mind, t.effort, "" if t.new else t.session), t.prompt, self.cfg.home,
                          self.env(), t.timeout, t.mind)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        env = self.env()
        env.pop("AGENT_BODY_BREATH", None)
        return self._talk(self._args(self.clerks_room, mind, effort), f"{system}\n\n{prompt}", self.clerks_room, env, timeout, mind)

    def _talk(self, args: list[str], prompt: str, cwd: Path, env: dict, timeout: int | None, mind: str) -> Result:
        talk = Talk(self, args, cwd, env, timeout)
        sid, said, usage, wrong, turns, done = "", [], {}, "", 0, False
        try:
            talk.write(prompt.encode("utf-8"))
            talk.close()
            for line in talk.lines():
                try:
                    ev = json.loads(line) if line.strip() else {}
                except ValueError:
                    continue
                kind, item = ev.get("type"), ev.get("item") or {}
                if kind == "thread.started":
                    sid = ev.get("thread_id") or ""
                elif kind == "item.completed":
                    turns += 1
                    if item.get("type") == "agent_message":
                        said.append(str(item.get("text") or ""))
                elif kind == "turn.completed":
                    usage, done = ev.get("usage") or {}, True
                elif kind in ("turn.failed", "error"):
                    wrong = json.dumps(ev)             # the shape of these is not documented, so all of it is read
                    done = done and kind == "error"    # an error by itself may be one it got over; the end decides
            code, err = talk.end()
        except BaseException as e:
            talk.kill()
            e.began = turns > 0
            raise
        if code != 0 or not done:
            words = wrong or err
            why = self.lost(words) or self.failure(words, f"codex exit {code}: {words.strip()[-600:] or 'no reason given'}")
            why.began = turns > 0
            raise why
        return Result(text=said[-1].strip() if said else "", ok=True, session_id=sid, model=mind, turns=turns,
                      usage={"input_tokens": usage.get("input_tokens"), "cache_read_input_tokens": usage.get("cached_input_tokens"),
                             "output_tokens": usage.get("output_tokens")})
