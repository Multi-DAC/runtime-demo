"""Claude Code (`claude -p`). The engine this body was built on, and the only one that hears a message mid-breath."""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

from ..midbreath import Mail
from ..usage import note_meter
from . import base
from .base import BreathError, Can, Engine, Result, Talk, Turn, local, tool_line

log = logging.getLogger("body.session")
SILENT_S = 300            # a streamed breath that has printed nothing at all by now is not going to

# The minds, named once: set_model, housekeeping and the subagents' default all read these.
OPUS = "claude-opus-5-6"
FABLE = "claude-fable-5-2"
SPARE = "claude-opus-5-5"    # when Opus 5.6 is overloaded or capped

CHANGELOG_RAW = "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"
CHANGELOG_PAGE = "https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md"
REFUSED_MAX_BYTES = 1_000_000
REFUSED_MIN_AGE = timedelta(hours=1)


class StreamFailed(BreathError):
    """The streamed CLI ended or went silent before the mind did anything, so running the breath again repeats nothing."""


class ClaudeCode(Engine):
    name = "claude_code"
    cli = "Claude Code"
    mind = "Claude"
    program = str(Path.home() / ".local" / "bin" / "claude.exe")
    processes = ("claude.exe",)
    can = Can(checked="daily use since September 2026")
    minds = {"opus": OPUS, "fable": FABLE}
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
    SIGN_IN = "claude auth login"
    skills_dir = ".claude/skills"
    boot_file = "CLAUDE.md"
    hook_says = 10_000            # "capped at 10,000 characters"; more goes into a file the mind is not told to read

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
                "includeCoAuthoredBy": False, "enableAllProjectMcpServers": True,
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
            self.exe, "-p",
            "--output-format", "json",
            "--model", t.mind,
            *(["--fallback-model", c.fallback_model] if c.fallback_model else []),
            "--effort", t.effort,
            "--settings", str(self._local / "claude-settings.json"),
            "--setting-sources", "user,project",   # project: Agent's skills in <home>/.claude/skills
            "--mcp-config", str(self._local / "mcp.json"),
            # not --strict-mcp-config: connectors on the account (mail, calendar) stay available to the session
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
                log.error("the streamed breath did not start (%s); running it the old way", e)
        return self._plain(args, t, env)

    def _stream(self, args: list[str], t: Turn, env: dict) -> Result:
        """The turn with its input held open. One thread owns the stream: it reads the CLI's events, and between them
        hands over anything new from Operator. The input is closed at the first result; a message written just before
        that is still read by the CLI and gets a turn, and a result, of its own."""
        i = args.index("--output-format")
        args = (args[:i] + ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                            "--replay-user-messages"] + args[i + 2:])
        talk = Talk(self, args, self.cfg.home, env, t.timeout)
        heard, mail, last_look = _Heard(self.cfg.state_dir), t.mail, time.monotonic()
        try:
            is_open = talk.write(user_line(t.prompt, str(uuid.uuid4())))
            for line in talk.lines():
                if line:
                    heard.line(line, mail)
                    if is_open and heard.results:
                        talk.close()
                        is_open = False
                if not heard.lines and talk.age > SILENT_S:
                    raise StreamFailed(f"nothing printed in {SILENT_S}s")
                if is_open and time.monotonic() - last_look >= 1:
                    last_look = time.monotonic()
                    try:
                        note = mail.take()
                        if note:
                            log.info("message(s) %s handed to the running breath", note.ids)
                            is_open = talk.write(user_line(note.text, note.uuid))
                    except Exception:  # noqa: BLE001 — the inbox must never end a breath; the message waits instead
                        log.exception("could not hand a message to the running breath")
            code, err = talk.end()
        except BaseException as e:
            talk.kill()
            e.began = bool(heard.models)
            raise
        res = heard.result(self, code, err, asked=t.mind, sid=t.session)
        res.also_answered = list(mail.by_final)
        return res

    def _plain(self, args: list[str], t: Turn, env: dict) -> Result:
        proc = base.run_once(args, engine=self, prompt=t.prompt, cwd=self.cfg.home, env=env, timeout=t.timeout)
        out, err = proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            data = None
        # only what the CLI says of itself: a reply may well tell of a session that was not found
        if (data is None or _is_error(data)) and (lost := self.lost(err + ((data or {}).get("result") or "" if data else out))):
            raise lost
        if data is None:
            if proc.returncode != 0:
                raise self.failure((out + err)[-600:], f"claude exit {proc.returncode}: {(err or out)[-600:]}")
            return Result(text=out.strip(), ok=True, session_id=t.session, model=t.mind)
        text = data.get("result") or ""
        if _is_error(data):
            why = self.failure(text or err, f"{data.get('subtype')}: {(text or err)[-600:]}")
            why.began = int(data.get("num_turns") or 0) > 1
            raise why
        # a background job that ended after the reply opens another turn, whose text is then `result`; the reply itself
        # is in earlier_results (Claude Code 2.1.353).
        used = list(data.get("modelUsage") or {})       # subagents' models are in here too, so only an absence tells
        return _result(data, text=_join([*(data.get("earlier_results") or []), text]), sid=t.session, model=t.mind,
                       models=[t.mind] if any(m.startswith(t.mind) for m in used) else used)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        """Not --bare: bare mode skips the subscription login. Instead the working directory is a neutral folder with no
        boot file above it, no project settings, no MCP servers, and the brief is appended to the system prompt. The
        self tree is reachable through --add-dir for reading and writing files."""
        args = [
            self.exe, "-p",
            "--output-format", "json",
            "--model", mind,
            "--effort", effort,
            "--append-system-prompt", system,
            "--setting-sources", "user",
            "--settings", str(self._local / "claude-housekeeping.json"),   # the housekeeping guard
            "--strict-mcp-config",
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
        if _is_error(data):
            raise self.failure(text or err, f"housekeeping {data.get('subtype')}: "
                               f"{(text or err or '(no detail)')[-600:]} [turns={data.get('num_turns')}]")
        return _result(data, text=text, sid="", model=mind, models=[])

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
    def read_transcript(cls, path: Path) -> Iterator[tuple[datetime, str, str]]:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") != "assistant" or obj.get("isSidechain"):
                    continue
                ts = local(obj.get("timestamp", ""))
                if not ts:
                    continue
                for block in (obj.get("message") or {}).get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    kind = block.get("type")
                    if kind == "text" and block.get("text", "").strip():
                        yield ts, "Agent", block["text"].strip()
                    elif kind == "thinking" and block.get("thinking", "").strip():      # usually only a signature is kept
                        yield ts, "Agent (thinking)", block["thinking"].strip()
                    elif kind == "tool_use":
                        yield ts, "tool", tool_line(block.get("name", "?"), block.get("input") or {})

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


def user_line(text: str, uid: str) -> bytes:
    """One message in the CLI's stream-json input. json.dumps keeps it on one line whatever the text holds."""
    return (json.dumps({"type": "user", "uuid": uid,
                        "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n").encode("utf-8")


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


def _is_error(data: dict) -> bool:
    return bool(data.get("is_error")) or data.get("subtype") not in (None, "success")


def _join(texts: list) -> str:
    return "\n\n".join(t.strip() for t in texts if isinstance(t, str) and t.strip())


def _result(data: dict, *, text: str, sid: str, model: str, models: list[str], **more) -> Result:
    return Result(**{"text": text, "ok": True, "session_id": data.get("session_id") or sid, "model": model, "models": models,
                     "usage": data.get("usage") or {}, "cost_usd": float(data.get("total_cost_usd") or 0),
                     "turns": int(data.get("num_turns") or 0), "raw": data,
                     "signin_ends": data.get("credential_expires_at"), **more})


def _week(ev: dict) -> tuple[float, float | None, str | None] | None:
    """(percent of the week used, when it resets, status) from a `rate_limit_event`, or None when it does not say."""
    info = ev.get("rate_limit_info") or {}
    week = (info.get("unifiedWindows") or {}).get("seven_day") or {}
    if not isinstance(week.get("utilization"), (int, float)):
        return None
    return round(week["utilization"] * 100, 1), week.get("resetsAt") or week.get("resets_at"), week.get("status") or info.get("status")


class _Heard:
    """What a streamed breath has said so far. The transcript passes through here, so nothing in it but the CLI's own
    results and stderr is ever searched for "usage limit" or "session not found": the breath may be reading this file."""

    def __init__(self, state_dir: Path | None = None):
        self.state_dir = state_dir
        self.lines = 0
        self.began = False                 # the mind has written something: the breath may not be run again
        self.results: list[dict] = []
        self.good: list[str] = []
        self.failure: str | None = None
        self.models: list[str] = []
        self.usage: dict = {}
        self.context: int | None = None

    def line(self, raw: bytes, mail: Mail) -> None:
        self.lines += 1
        try:
            ev = json.loads(raw)
            self._event(ev, mail)
        except Exception as e:  # noqa: BLE001 — a line this body cannot read must not end the breath that printed it
            log.warning("unread line from the breath (%s): %s", type(e).__name__, raw[:200])

    def _event(self, ev: dict, mail: Mail) -> None:
        kind = ev.get("type")
        if kind == "result":
            self._take_result(ev, mail)
            return
        if kind == "rate_limit_event" and self.state_dir:
            week = _week(ev)
            if week:
                note_meter(self.state_dir, *week)
            return
        if kind not in ("assistant", "user") or ev.get("parent_tool_use_id"):
            return                                             # a subagent's words are not the breath's
        msg = ev.get("message") or {}
        blocks = msg.get("content")
        blocks = [b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
        if kind == "assistant":
            self.began = True
            m = msg.get("model")
            if m and not m.startswith("<"):
                if m not in self.models:
                    self.models.append(m)
                u = msg.get("usage") or {}
                self.context = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                                "cache_creation_input_tokens")) or self.context
            for b in blocks:
                if b.get("type") == "tool_use":
                    mail.tool_called(str(b.get("id")), str(b.get("name")))
        else:
            if ev.get("isReplay") and ev.get("uuid"):
                mail.saw(ev["uuid"])
            for b in blocks:
                if b.get("type") == "tool_result":
                    c = b.get("content")
                    if isinstance(c, list):
                        c = " ".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
                    mail.tool_returned(str(b.get("tool_use_id")), str(c or ""), bool(b.get("is_error")))

    def _take_result(self, ev: dict, mail: Mail) -> None:
        self.results.append(ev)
        for k, v in (ev.get("usage") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                self.usage[k] = self.usage.get(k, 0) + v
        text = ev.get("result") or ""
        if _is_error(ev):
            self.failure = text or "; ".join(map(str, ev.get("errors") or []))
            return
        if text.strip():
            self.good.append(text)
            mail.wrote_final()

    def result(self, engine: Engine, code: int, err: str, asked: str, sid: str) -> Result:
        if not self.good and (self.failure is not None or not self.results):
            said = f"{self.failure or ''}\n{err}"
            lost = engine.lost(said)
            if lost:
                raise lost
            # stderr is asked only when the CLI gave no reason: a tool server's own "failed to authenticate" lands there
            why = engine.failure(self.failure or err, f"claude exit {code}: {said.strip()[-600:] or 'no reason given'}")
            why.began = bool(self.models)
            if type(why) is not BreathError:
                raise why
            if not self.began and self.failure is None:
                raise StreamFailed(f"exit {code}: {err[-300:].strip() or 'no output'}")
            raise why
        if self.failure is not None:
            log.warning("a later turn of the breath failed after a good answer: %s", self.failure[:300])
        return _result(self.results[-1], text=_join(self.good), sid=sid, model=self.models[-1] if self.models else asked,
                       models=self.models, usage=self.usage, context=self.context,
                       cost_usd=max(float(r.get("total_cost_usd") or 0) for r in self.results),
                       turns=sum(int(r.get("num_turns") or 0) for r in self.results))
