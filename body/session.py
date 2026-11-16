"""The persistent Claude Code session, and the throwaway housekeeping runner.

One session per day. Every breath resumes it. The body never sees the identity: the session's
working directory is the self tree, and Claude Code reads CLAUDE.md there.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import Config

log = logging.getLogger("body.session")

CAP_RE = re.compile(r"(usage limit|weekly limit|reached your|limit reached|rate limit|usage cap|"
                    r"out of extra usage|resets? (at|in|on)|try again)", re.I)
NO_SESSION_RE = re.compile(r"(no conversation found|session not found|could not find session)", re.I)
IN_USE_RE = re.compile(r"session id \S+ is already in use", re.I)
RESET_RE = re.compile(r"resets?\s+(?:at\s+)?([^\n.]+?)(?:\.|$|\n)", re.I)


class BreathError(Exception):
    pass


class CapError(BreathError):
    def __init__(self, text: str):
        super().__init__(text)
        m = RESET_RE.search(text or "")
        self.reset_hint = m.group(1).strip() if m else ""


class SessionMissing(BreathError):
    pass


class SessionInUse(BreathError):
    """--session-id was given for a session Claude Code has already written."""


@dataclass
class Result:
    text: str
    ok: bool
    session_id: str
    model: str
    usage: dict = field(default_factory=dict)
    cost_usd: float = 0.0
    turns: int = 0
    raw: dict = field(default_factory=dict)


class Session:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.path = cfg.state_dir / "session.json"
        self.state = self._load()

    # ---------------------------------------------------------------- state
    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        return {}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def id(self) -> str | None:
        return self.state.get("id")

    def ensure(self) -> str:
        if not self.state.get("id"):
            self.state = {
                "id": str(uuid.uuid4()),
                "created": False,
                "started_at": datetime.now().isoformat(timespec="seconds"),
                "day": datetime.now().date().isoformat(),
                "breaths": 0,
                "last_breath_at": None,
            }
            self._save()
            log.info("new session %s", self.state["id"])
        return self.state["id"]

    def _mark_created(self) -> None:
        if self.state.get("id") and not self.state.get("created"):
            self.state["created"] = True
            self._save()

    def rotate(self, reason: str) -> None:
        if self.state.get("id"):
            hist = self.cfg.state_dir / "sessions.jsonl"
            with hist.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({**self.state, "closed_at": datetime.now().isoformat(timespec="seconds"),
                                     "reason": reason}) + "\n")
            log.info("session %s closed (%s) after %s breaths", self.state["id"], reason, self.state.get("breaths"))
        self.state = {}
        self._save()

    # ---------------------------------------------------------------- breaths
    def _base_args(self, model: str, effort: str) -> list[str]:
        c = self.cfg
        return [
            c.claude_bin, "-p",
            "--output-format", "json",
            "--model", model,
            "--fallback-model", c.fallback_model,
            "--effort", effort,
            "--settings", str(c.settings_file),
            "--setting-sources", "user,project",   # project: Agent's skills in <home>/.claude/skills
            "--mcp-config", str(c.mcp_file),
            # not --strict-mcp-config: the account's claude.ai connectors (Gmail, Calendar, Drive)
            # stay available to the session
            "--permission-mode", "bypassPermissions",
            "--autocompact", c.autocompact,
            "--add-dir", str(c.archive), str(c.runtime), str(c.repos),
        ]

    def breathe(self, prompt: str, *, kind: str, label: str, effort: str | None = None,
                timeout: int | None = None, model: str | None = None) -> Result:
        """Run one turn in the persistent session. Raises CapError / SessionMissing / BreathError."""
        sid = self.ensure()
        model = model or self.cfg.self_model
        effort = effort or (self.cfg.effort_conversation if kind == "telegram" else self.cfg.effort_drive)
        if timeout is None:
            timeout = self.cfg.breath_timeout_conversation if kind == "telegram" else self.cfg.breath_timeout_drive
        timeout = timeout or None   # 0 means no limit: a breath runs until Agent is done

        def attempt(sid: str, resume: bool) -> Result:
            args = self._base_args(model, effort)
            args += (["--resume", sid] if resume else ["--session-id", sid])
            if not resume:
                # Claude Code writes the transcript as it starts, so the session is real from here
                # on whether or not this breath comes back. Record that before the call rather than
                # after it: a breath that caps, crashes, or is killed with the machine would
                # otherwise leave the state claiming the session was never made, and the next
                # --session-id is refused as "already in use". If the
                # transcript turns out never to have been written, SessionMissing rotates instead.
                self._mark_created()
            return self._run(args, prompt, timeout)

        started = datetime.now()
        try:
            try:
                res = attempt(sid, bool(self.state.get("created")))
            except SessionInUse:
                # State lost track of a session that does exist. One with breaths behind it is
                # resumed; a stub holds nothing worth keeping, so it is left behind.
                if self.state.get("breaths"):
                    log.warning("session %s already exists; resuming it", sid)
                    res = attempt(sid, True)
                else:
                    log.warning("session %s already exists but holds no breaths; starting a fresh one", sid)
                    self.rotate("stranded before its first breath")
                    sid = self.ensure()
                    res = attempt(sid, False)
            except SessionMissing:
                log.warning("session %s missing on resume; starting a fresh one", sid)
                self.rotate("missing on resume")
                sid = self.ensure()
                res = attempt(sid, False)
        except BreathError:
            # A session that has never been breathed in holds nothing to keep, and what its
            # transcript does hold is the refusal that just failed — an assistant turn Agent would
            # resume as its own words. Retry (the fallback mind, or the next message) starts clean.
            if not self.state.get("breaths"):
                self.rotate("failed before its first breath")
            raise
        self.state["breaths"] = self.state.get("breaths", 0) + 1
        self.state["last_breath_at"] = datetime.now().isoformat(timespec="seconds")
        self.state["last_kind"] = kind
        self.state["last_label"] = label
        self._save()
        log.info("breath %s/%s ok=%s turns=%s cache_read=%s create=%s out=%s %.0fs",
                 kind, label, res.ok, res.turns, res.usage.get("cache_read_input_tokens"),
                 res.usage.get("cache_creation_input_tokens"), res.usage.get("output_tokens"),
                 (datetime.now() - started).total_seconds())
        return res

    def _run(self, args: list[str], prompt: str, timeout: int | None) -> Result:
        env = _child_env(self.cfg)
        # the same window for every agent in the breath's process tree, not just the main session:
        # Claude Code reads this env var ahead of --autocompact, subagents included
        if self.cfg.autocompact != "auto":
            env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = self.cfg.autocompact
        try:
            proc = subprocess.run(
                args, input=prompt.encode("utf-8"), capture_output=True, timeout=timeout,
                cwd=str(self.cfg.home), env=env,
            )
        except subprocess.TimeoutExpired as e:
            raise BreathError(f"breath stopped by the configured time limit ({timeout}s)") from e
        out = proc.stdout.decode("utf-8", "replace")
        err = proc.stderr.decode("utf-8", "replace")
        if IN_USE_RE.search(out + err):
            raise SessionInUse((out + err)[-300:])
        if NO_SESSION_RE.search(out + err):
            raise SessionMissing((out + err)[-300:])
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            if proc.returncode != 0:
                if CAP_RE.search(out + err):
                    raise CapError((out + err)[-600:])
                raise BreathError(f"claude exit {proc.returncode}: {(err or out)[-600:]}")
            return Result(text=out.strip(), ok=True, session_id=self.state.get("id", ""), model=args[args.index("--model") + 1])
        text = data.get("result") or ""
        is_err = bool(data.get("is_error")) or data.get("subtype") not in (None, "success")
        if is_err:
            if CAP_RE.search(text) or CAP_RE.search(err):
                raise CapError(text or err)
            raise BreathError(f"{data.get('subtype')}: {(text or err)[-600:]}")
        usage = data.get("usage") or {}
        return Result(
            text=text, ok=True, session_id=data.get("session_id") or self.state.get("id", ""),
            model=args[args.index("--model") + 1], usage=usage,
            cost_usd=float(data.get("total_cost_usd") or 0), turns=int(data.get("num_turns") or 0), raw=data,
        )


def _child_env(cfg: Config) -> dict:
    import os
    env = dict(os.environ)
    env["AGENT_HOME"] = str(cfg.home)
    env["AGENT_RUNTIME"] = str(cfg.runtime)
    env["AGENT_REPOS"] = str(cfg.repos)
    env["AGENT_BODY_BREATH"] = "1"   # the body logs prompts and replies itself; hooks stand down
    # Agent's own python first (the Store alias would otherwise shadow it), then git and gh
    env["PATH"] = ";".join([str(cfg.home / ".venv" / "Scripts"), r"C:\Program Files\Git\cmd",
                            r"C:\Program Files\GitHub CLI", env.get("PATH", "")])
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # Claude Code gives an MCP server 30 s to answer `initialize`. The tool server answers in ~0.5 s now that dense
    # search lives in a worker, but a cold start can spend most of that on imports; this is the backstop.
    env.setdefault("MCP_TIMEOUT", "60000")
    return env


def housekeeping(cfg: Config, prompt: str, system: str, *, allowed_tools: str = "Read,Write,Glob,Grep",
                 max_turns: int = 24, timeout: int = 1800, effort: str = "medium") -> Result:
    """A throwaway session that is NOT Agent.

    Not --bare: bare mode skips the subscription login. Instead the working directory is a neutral
    folder with no CLAUDE.md above it, no project settings, no MCP servers, and the brief is appended
    to the system prompt. The self tree is reachable through --add-dir for reading and writing files.
    """
    workdir = cfg.state_dir / "housekeeping"
    workdir.mkdir(parents=True, exist_ok=True)
    args = [
        cfg.claude_bin, "-p",
        "--output-format", "json",
        "--model", cfg.housekeeping_model,
        "--effort", effort,
        "--append-system-prompt", system,
        "--setting-sources", "user",
        "--settings", str(cfg.runtime / "config" / "housekeeping-settings.json"),   # the housekeeping guard
        "--strict-mcp-config",
        "--allowedTools", allowed_tools,
        "--permission-mode", "bypassPermissions",
        "--max-turns", str(max_turns),
        "--add-dir", str(cfg.home),
    ]
    env = _child_env(cfg)
    env.pop("AGENT_BODY_BREATH", None)
    proc = subprocess.run(args, input=prompt.encode("utf-8"), capture_output=True, timeout=timeout,
                          cwd=str(workdir), env=env)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise BreathError(f"housekeeping exit {proc.returncode}: {(err or out)[-600:]}")
    text = data.get("result") or ""
    if data.get("is_error") or data.get("subtype") not in (None, "success"):
        if CAP_RE.search(text) or CAP_RE.search(err):
            raise CapError(text or err)
        raise BreathError(f"housekeeping {data.get('subtype')}: {(text or err or '(no detail)')[-600:]} "
                          f"[turns={data.get('num_turns')}]")
    return Result(text=text, ok=True, session_id=data.get("session_id", ""), model=cfg.housekeeping_model,
                  usage=data.get("usage") or {}, cost_usd=float(data.get("total_cost_usd") or 0),
                  turns=int(data.get("num_turns") or 0), raw=data)
