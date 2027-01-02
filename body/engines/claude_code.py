"""Claude Code (`claude -p`). The engine this body was built on."""
from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

from . import base, stream
from .. import paths
from ..machine import exe
from .base import Can, Engine, Result, Turn
from .stream import StreamFailed

log = logging.getLogger("body.session")

# The minds, named once: set_model, housekeeping and the subagents' default all read these.
OPUS = "claude-opus-5-6"
FABLE = "claude-fable-5-2"
SONNET = "claude-sonnet-5-6"
HAIKU = "claude-haiku-5-5"
SPARE = "claude-opus-5-5"    # when Opus 5.6 is overloaded or capped

CHANGELOG_RAW = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
CHANGELOG_PAGE = "https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md"
REFUSED_MAX_BYTES = 1_000_000
REFUSED_MIN_AGE = timedelta(hours=1)


def _rule_path(p: Path) -> str:
    """A path as its permission rules want it: //c/agents/x for a folder on drive C, and //home/x for /home/x."""
    text = p.resolve().as_posix()
    return f"//{text[0].lower()}{text[2:]}" if text[1:2] == ":" else f"/{text}"


class ClaudeCode(Engine):
    name = "claude_code"
    cli = "Claude Code"
    mind = "Claude"
    program = "claude"
    processes = ("claude",)
    can = Can(clerk_servers=True, clerk_web="search and read", checked="daily use since September 2026")
    others_servers = True            # left out below, unless some are let in by name; then the guard keeps out the rest
    minds = {"opus": OPUS, "fable": FABLE, "sonnet": SONNET, "haiku": HAIKU}
    default_mind, spare_mind = OPUS, SPARE

    # The wording changes between versions, and a cap that is not recognised is an ordinary failure: the fallback mind
    # is never tried. "hit your … limit" (any model's name, or none) and "resets <time>" cover the ones seen so far.
    CAP = re.compile(r"(usage limit|weekly limit|reached your|limit reached|rate limit|usage cap|"
                     r"out of extra usage|resets? (at|in|on)|try again|"
                     r"hit your (?:[\w.-]+ ){0,3}limit|resets? \d)", re.I)
    NETWORK = re.compile(r"can't reach the api|unable to connect to api|connection error|check your internet|fetch failed|"
                         r"socket hang up|socket connection was closed|"
                         r"\b(ENOTFOUND|EAI_AGAIN|ECONNRESET|ECONNREFUSED|ECONNABORTED|ETIMEDOUT|ENETUNREACH|EHOSTUNREACH)\b", re.I)
    SERVICE = re.compile(r"api error: (5\d\d|403)\b|overloaded|cloudflare|internal server error|request timed out", re.I)
    SIGNIN = re.compile(r"failed to authenticate|not logged in|run /login|auth login|api error: 401\b", re.I)
    MISSING = re.compile(r"(no conversation found|session not found|could not find session)", re.I)

    HOST = ("api.anthropic.com", 443)
    CREDENTIALS = Path.home() / ".claude" / ".credentials.json"
    switches_off = (".claude/settings.json", {"disableAllHooks": True})
    SIGN_IN = "claude auth login"
    skills_dir = ".claude/skills"
    boot_file = "CLAUDE.md"
    winget = "Anthropic.ClaudeCode"
    brew = "--cask claude-code"
    script = "https://claude.ai/install.sh"
    places = (Path.home() / ".local" / "bin" / exe("claude"),)
    account = "a Claude subscription, or an Anthropic Console account that pays by use"
    page = "https://code.claude.com/docs/en/setup"
    hook_says = 10_000            # "capped at 10,000 characters"; more goes into a file the mind is not told to read

    @classmethod
    def signed_in(cls, start: list[str]) -> bool | None:
        p = base.ask(start, "auth", "status")
        try:
            return bool(json.loads(p.stdout)["loggedIn"]) if p else None
        except (ValueError, KeyError, TypeError):
            return None

    # ---------------------------------------------------------------- what the CLI reads
    @property
    def _local(self) -> Path:
        return self.cfg.state_dir / "engine"

    def files(self) -> dict[Path, object]:
        def on(script: str, timeout: int = 20, **more) -> list:
            return [{**more, "hooks": [{"type": "command", "command": self.hook(script), "timeout": timeout}]}]
        # every tool, not a list of names: a new one that runs commands (Monitor was one) would pass unasked
        acts = "*"
        utf8 = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        own = {"AGENT_HOME": str(self.cfg.home), "AGENT_ENGINE": self.name}
        out = {
            self._local / "claude-settings.json": {
                "includeCoAuthoredBy": False, "disableAllHooks": False, "enableAllProjectMcpServers": False,
                 "permissions": {"deny": [f"Read({_rule_path(f)})" for f in paths.with_keys()]},
                "env": {**utf8, **own, "CLAUDE_CODE_SUBAGENT_MODEL": self.cfg.self_model or OPUS},
                "hooks": {"SessionStart": on("session_start.py", 60), "PreCompact": on("pre_compact.py"),
                          "UserPromptSubmit": on("prompt_log.py"), "Stop": on("stop_log.py"),
                          "PreToolUse": on("guard.py", matcher=acts)}},
            self._local / "claude-housekeeping.json": {
                "includeCoAuthoredBy": False, "env": {**utf8, **own},
                "hooks": {"PreToolUse": on("housekeeping_guard.py", matcher=acts)}},
            self._local / "mcp.json": self.tool_servers(),
        }
        # The other CLIs read AGENTS.md; this one reads CLAUDE.md, which can point there. One that says more is left alone.
        boot = self.cfg.home / "CLAUDE.md"
        if (self.cfg.home / "AGENTS.md").is_file() and not boot.exists():
            out[boot] = "@AGENTS.md\n"
        return out

    # ---------------------------------------------------------------- turns
    def env(self) -> dict[str, str]:
        env = super().env()
        # Claude Code gives an MCP server 30 s to answer `initialize`. The tool server answers in ~0.5 s now that dense
        # search lives in a worker, but a cold start can spend most of that on imports; this is the backstop.
        env.setdefault("MCP_TIMEOUT", "60000")
        return env

    def _args(self, t: Turn) -> list[str]:
        c = self.cfg
        return [
            *self.start, "-p",
            "--output-format", "json",
            "--model", t.mind,
            *(["--fallback-model", c.fallback_model] if c.fallback_model else []),
            "--effort", t.effort,
            "--settings", str(self._local / "claude-settings.json"),
            "--setting-sources", "user,project",   # project: Agent's skills in <home>/.claude/skills
            "--mcp-config", str(self._local / "mcp.json"),
            # the connectors of the account (mail, calendar) and the user's own servers, only where Operator wants them
            *([] if paths.ruled("AGENT_OTHER_SERVERS").strip() else ["--strict-mcp-config"]),
            "--permission-mode", "bypassPermissions",
            "--autocompact", c.autocompact,
            "--add-dir", str(c.archive), str(c.runtime), str(c.repos),
            *(["--session-id", t.session] if t.new else ["--resume", t.session]),
        ]

    def turn(self, t: Turn) -> Result:
        """With `mail`, the turn is streamed and messages reach it while it runs (body/midbreath.py); without it, or
        with AGENT_STREAM=0, it is one prompt in and one JSON result out."""
        env = self.env()
        # the same window for every agent in the breath's process tree, not just the main session:
        # Claude Code reads this env var ahead of --autocompact, subagents included
        if self.cfg.autocompact != "auto":
            env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = self.cfg.autocompact
        args = self._args(t)
        if t.mail is not None and self.cfg.stream:
            try:
                return self._stream(args, t, env)
            except StreamFailed as e:
                # a session id it did manage to take is refused below as "already in use", which Session.breathe heals
                log.error("the streamed run did not start (%s); running it the old way", e)
        return self._plain(args, t, env)

    def _stream(self, args: list[str], t: Turn, env: dict) -> Result:
        i = args.index("--output-format")
        args = (args[:i] + ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                            "--replay-user-messages"] + args[i + 2:])
        return stream.converse(self, args, t, env)

    def _plain(self, args: list[str], t: Turn, env: dict) -> Result:
        proc = base.run_once(args, engine=self, prompt=t.prompt, cwd=self.cfg.home, env=env, timeout=t.timeout)
        out, err = proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            data = None
        # only what the CLI says of itself: a reply may well tell of a session that was not found
        if (data is None or stream.is_error(data)) and (lost := self.lost(err + ((data or {}).get("result") or "" if data else out))):
            raise lost
        if data is None:
            if proc.returncode != 0:
                raise self.failure((out + err)[-600:], f"claude exit {proc.returncode}: {(err or out)[-600:]}")
            return Result(text=out.strip(), ok=True, session_id=t.session, model=t.mind)
        text = data.get("result") or ""
        if stream.is_error(data):
            why = self.failure(text or err, f"{data.get('subtype')}: {(text or err)[-600:]}")
            why.began = int(data.get("num_turns") or 0) > 1
            raise why
        # a background job that ended after the reply opens another turn, whose text is then `result`; the reply itself
        # is in earlier_results (Claude Code 2.1.353).
        used = list(data.get("modelUsage") or {})       # subagents' models are in here too, so only an absence tells
        return stream.result(data, text=stream.join([*(data.get("earlier_results") or []), text]), sid=t.session, model=t.mind,
                       models=[t.mind] if any(m.startswith(t.mind) for m in used) else used)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int, servers: dict | None = None) -> Result:
        """Not --bare: bare mode skips the subscription login. Instead the working directory is a neutral folder with no
        boot file above it, no project settings, no MCP servers, and the brief is appended to the system prompt. The
        self tree is reachable through --add-dir for reading and writing files."""
        if servers:
            (at := self._local / "clerk-mcp.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        args = [
            *self.start, "-p",
            "--output-format", "json",
            "--model", mind,
            "--effort", effort,
            "--append-system-prompt", system,
            "--setting-sources", "user",
            "--settings", str(self._local / "claude-housekeeping.json"),   # the housekeeping guard
            "--strict-mcp-config", *(["--mcp-config", str(at)] if servers else []),
            "--allowedTools", tools,
            "--permission-mode", "bypassPermissions",
            "--max-turns", str(max_turns),
            "--add-dir", str(self.cfg.home),
        ]
        env = self.env()
        env.pop("AGENT_BODY_BREATH", None)
        proc = base.run_once(args, engine=self, prompt=prompt, cwd=self.clerks_room, env=env, timeout=timeout)
        out, err = proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            raise self.failure((err or out)[-600:], f"housekeeping exit {proc.returncode}: {(err or out)[-600:]}")
        text = data.get("result") or ""
        if stream.is_error(data):
            raise self.failure(text or err, f"housekeeping {data.get('subtype')}: "
                               f"{(text or err or '(no detail)')[-600:]} [turns={data.get('num_turns')}]")
        return stream.result(data, text=text, sid="", model=mind, models=[])

    # ---------------------------------------------------------------- what the CLI keeps
    @classmethod
    def _project(cls, home: Path) -> Path:
        """~/.claude/projects/<the home's path with every other character than letters and digits turned into '-'>"""
        return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(home))

    @classmethod
    def transcript_dir(cls, home: Path) -> Path | None:
        return cls._project(home)

    @classmethod
    def memory_dir(cls, home: Path) -> Path | None:
        return cls._project(home) / "memory"

    @classmethod
    def records(cls, home: Path) -> list[Path]:
        """With the transcripts lie those of the helpers and long results, and elsewhere each file as it was before a session changed it."""
        kept = cls._project(home)
        return [kept, *(d for f in kept.glob("*.jsonl") if (d := Path.home() / ".claude" / "file-history" / f.stem).is_dir())]

    @classmethod
    def forget(cls, home: Path) -> None:
        for d in cls.records(home):
            shutil.rmtree(d, ignore_errors=True)

    @classmethod
    def read_transcript(cls, path: Path) -> Iterator[tuple[datetime, str, str]]:
        return stream.read_transcript(path)

    def prune(self, now: datetime | None = None, projects: Path | None = None) -> str:
        """Delete the empty session transcripts a usage cap leaves behind (one per refused retry), so the record of
        Agent's sessions holds sessions. Never the open session, never anything under an hour old."""
        folder = self._project(self.cfg.home)
        folder = projects / folder.name if projects else folder
        if not folder.is_dir():
            return "no transcript folder"
        now = now or datetime.now()
        try:
            open_id = json.loads((self.cfg.state_dir / "session.json").read_text(encoding="utf-8")).get("id")
        except (OSError, ValueError):
            open_id = None
        removed = 0
        for p in folder.glob("*.jsonl"):
            try:
                st = p.stat()
                if (p.stem == open_id or st.st_size > REFUSED_MAX_BYTES
                        or now - datetime.fromtimestamp(st.st_mtime) < REFUSED_MIN_AGE or not _only_refused(p)):
                    continue
                p.unlink()
                if (folder / p.stem).is_dir():
                    shutil.rmtree(folder / p.stem, ignore_errors=True)
                removed += 1
            except OSError:
                continue
        log.info("pruned %d refused-session transcripts", removed)
        return f"removed {removed} refused-session transcript(s)"

    @classmethod
    def changes(cls, old: str, new: str) -> tuple[list[str] | None, int, str]:
        """The changelog's bullets for versions after `old` up to `new`: additions and changes, and a count of fixes."""
        try:
            import httpx
            text = httpx.get(CHANGELOG_RAW, timeout=8, follow_redirects=True).text
        except Exception:  # noqa: BLE001
            return None, 0, CHANGELOG_PAGE
        key = (lambda v: tuple(int(x) for x in v.split(".")))
        added, fixes, current = [], 0, None
        for line in text.splitlines():
            m = re.match(r"^##\s+(\d+\.\d+\.\d+)", line)
            if m:
                current = m.group(1)
            elif current and key(old) < key(current) <= key(new) and line.startswith("- "):
                item = line[2:].strip()
                if item.lower().startswith("fixed"):
                    fixes += 1
                else:
                    added.append(item if len(item) <= 220 else item[:220] + " …")
        return added, fixes, CHANGELOG_PAGE


def _only_refused(path: Path) -> bool:
    """A transcript in which no model ever answered: every assistant turn is Claude Code's own
    '<synthetic>' notice (a usage limit), and there is at least one."""
    seen = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            return False
        if row.get("type") == "assistant":
            if (row.get("message") or {}).get("model") != "<synthetic>":
                return False
            seen = True
    return seen
