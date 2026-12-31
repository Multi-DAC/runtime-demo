"""The persistent Claude Code session, and the throwaway housekeeping runner.

One session per day. Every breath resumes it. The body never sees the identity: the session's
working directory is the self tree, and Claude Code reads CLAUDE.md there.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import Config
from .midbreath import Mail, user_line
from .outage import kind_of
from .usage import note_meter

log = logging.getLogger("body.session")

# The wording changes between versions, and a cap that is not recognised is an ordinary failure: the fallback mind is
# never tried. "hit your … limit" (any model's name, or none) and "resets <time>" cover the ones seen so far.
CAP_RE = re.compile(r"(usage limit|weekly limit|reached your|limit reached|rate limit|usage cap|"
                    r"out of extra usage|resets? (at|in|on)|try again|"
                    r"hit your (?:[\w.-]+ ){0,3}limit|resets? \d)", re.I)
NO_SESSION_RE = re.compile(r"(no conversation found|session not found|could not find session)", re.I)
IN_USE_RE = re.compile(r"session id \S+ is already in use", re.I)
LAST_WORD_S = 30          # how long a CLI that has closed its output may take to exit
SILENT_S = 300            # a streamed breath that has printed nothing at all by now is not going to
RESET_RE = re.compile(r"resets?\s+(?:at\s+)?([^\n.]+?)(?:\.|$|\n)", re.I)


class BreathError(Exception):
    began = False          # a mind had written before it broke off, so some of the work may stand


class CapError(BreathError):
    def __init__(self, text: str):
        super().__init__(text)
        m = RESET_RE.search(text or "")
        self.reset_hint = m.group(1).strip() if m else ""


class OutageError(BreathError):
    """Claude could not be reached. `kind` is network, signin, service or program (body/outage.py)."""

    def __init__(self, text: str, kind: str):
        super().__init__(text)
        self.kind = kind


def _not_started(e: OSError) -> OutageError:
    return OutageError(f"Claude Code could not be started: {e}", "program")


def _why(said: str, otherwise: str) -> BreathError:
    """The failure a CLI's own error text describes. An outage is asked about first: it may also say "try again"."""
    kind = kind_of(said)
    if kind:
        return OutageError(otherwise, kind)
    return CapError(said) if CAP_RE.search(said) else BreathError(otherwise)


class SessionMissing(BreathError):
    pass


class SessionInUse(BreathError):
    """--session-id was given for a session Claude Code has already written."""


class StreamFailed(BreathError):
    """The streamed CLI ended or went silent before the mind did anything, so running the breath again repeats nothing."""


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
    models: list[str] = field(default_factory=list)      # every mind that wrote part of the breath, as the CLI names them
    asked: str = ""                                      # the mind the body asked for
    also_answered: list[int] = field(default_factory=list)   # messages that came mid-reply, answered by this text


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
        try:
            tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:       # held by a reader, say; the next breath writes it again, and this one has been made
            log.error("session.json was not written (%s); going on with what is in memory", e)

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
                timeout: int | None = None, model: str | None = None, mail: Mail | None = None) -> Result:
        """Run one turn in the persistent session. Raises CapError / SessionMissing / BreathError.
        With `mail`, the breath is streamed and Operator's messages reach it while it runs (body/midbreath.py);
        without it, or with AGENT_STREAM=0, it is one prompt in and one JSON result out."""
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
            if mail is not None and self.cfg.stream:
                try:
                    return self._run_stream(args, prompt, timeout, mail)
                except StreamFailed as e:
                    # a session id it did manage to take is refused below as "already in use", which breathe() heals
                    log.error("the streamed breath did not start (%s); running it the old way", e)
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
        res.asked = model
        self.state["breaths"] = self.state.get("breaths", 0) + 1
        self.state["last_breath_at"] = datetime.now().isoformat(timespec="seconds")
        self.state["last_kind"] = kind
        self.state["last_label"] = label
        self._save()
        log.info("breath %s/%s ok=%s turns=%s cache_read=%s create=%s out=%s mind=%s %.0fs",
                 kind, label, res.ok, res.turns, res.usage.get("cache_read_input_tokens"),
                 res.usage.get("cache_creation_input_tokens"), res.usage.get("output_tokens"),
                 "+".join(res.models) or "?", (datetime.now() - started).total_seconds())
        return res

    def _breath_env(self) -> dict:
        env = _child_env(self.cfg)
        # the same window for every agent in the breath's process tree, not just the main session:
        # Claude Code reads this env var ahead of --autocompact, subagents included
        if self.cfg.autocompact != "auto":
            env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = self.cfg.autocompact
        return env

    def _run_stream(self, args: list[str], prompt: str, timeout: int | None, mail: Mail) -> Result:
        """The same breath with its input held open. One thread owns the stream: it reads the CLI's events, and
        between them hands over anything new from Operator. The input is closed at the first result; a message written
        just before that is still read by the CLI and gets a turn, and a result, of its own."""
        i = args.index("--output-format")
        args = (args[:i] + ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                            "--replay-user-messages"] + args[i + 2:])
        try:
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    cwd=str(self.cfg.home), env=self._breath_env())
        except OSError as e:
            raise _not_started(e) from e
        lines: queue.Queue = queue.Queue()
        errs: list[bytes] = []

        def pump_out() -> None:
            for raw in proc.stdout:
                lines.put(raw)
            lines.put(None)

        threading.Thread(target=pump_out, name="breath-out", daemon=True).start()
        threading.Thread(target=lambda: errs.extend(proc.stderr), name="breath-err", daemon=True).start()

        def write(text: str, uid: str) -> bool:
            try:
                proc.stdin.write(user_line(text, uid))
                proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

        def close() -> None:
            try:
                proc.stdin.close()
            except OSError:
                pass

        heard = _Heard(self.cfg.state_dir)
        started = last_look = last_line = time.monotonic()
        is_open = write(prompt, str(uuid.uuid4()))
        try:
            while True:
                try:
                    line = lines.get(timeout=1.0)
                except queue.Empty:
                    line = b""
                now = time.monotonic()
                if line is None:
                    break
                if line:
                    last_line = now
                    heard.line(line, mail)
                    if is_open and heard.results:
                        close()
                        is_open = False
                elif proc.poll() is not None and now - last_line > 5:
                    break       # it has exited, and something it started still holds the pipe
                if timeout and now - started > timeout:
                    raise BreathError(f"breath stopped by the configured time limit ({timeout}s)")
                if not heard.lines and now - started > SILENT_S:
                    raise StreamFailed(f"nothing printed in {SILENT_S}s")
                if is_open and now - last_look >= 1:
                    last_look = now
                    try:
                        note = mail.take()
                        if note:
                            log.info("message(s) %s handed to the running breath", note.ids)
                            is_open = write(note.text, note.uuid)
                    except Exception:  # noqa: BLE001 — the inbox must never end a breath; the message waits instead
                        log.exception("could not hand a message to the running breath")
            try:
                code = proc.wait(timeout=LAST_WORD_S)
            except subprocess.TimeoutExpired:         # it has said everything and will not go: keep what it said
                log.warning("the CLI had not exited %ss after its last word; stopped", LAST_WORD_S)
                proc.kill()
                code = 0
        except BaseException as e:
            proc.kill()
            e.began = bool(heard.models)
            raise
        err = b"".join(errs).decode("utf-8", "replace")
        res = heard.result(code, err, asked=args[args.index("--model") + 1], sid=self.state.get("id", ""))
        res.also_answered = list(mail.by_final)
        return res

    def _run(self, args: list[str], prompt: str, timeout: int | None) -> Result:
        env = self._breath_env()
        try:
            proc = subprocess.run(
                args, input=prompt.encode("utf-8"), capture_output=True, timeout=timeout,
                cwd=str(self.cfg.home), env=env,
            )
        except subprocess.TimeoutExpired as e:
            raise BreathError(f"breath stopped by the configured time limit ({timeout}s)") from e
        except OSError as e:
            raise _not_started(e) from e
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
                raise _why((out + err)[-600:], f"claude exit {proc.returncode}: {(err or out)[-600:]}")
            return Result(text=out.strip(), ok=True, session_id=self.state.get("id", ""), model=args[args.index("--model") + 1])
        text = data.get("result") or ""
        is_err = _is_error(data)
        if is_err:
            why = _why(text or err, f"{data.get('subtype')}: {(text or err)[-600:]}")
            why.began = int(data.get("num_turns") or 0) > 1
            raise why
        usage = data.get("usage") or {}
        # a background job that ended after the reply opens another turn, whose text is then `result`; the reply itself
        # is in earlier_results (Claude Code 2.1.353).
        used = list(data.get("modelUsage") or {})       # subagents' models are in here too, so only an absence tells
        asked = args[args.index("--model") + 1]
        return Result(
            models=[asked] if any(m.startswith(asked) for m in used) else used,
            text=_join([*(data.get("earlier_results") or []), text]), ok=True,
            session_id=data.get("session_id") or self.state.get("id", ""),
            model=args[args.index("--model") + 1], usage=usage,
            cost_usd=float(data.get("total_cost_usd") or 0), turns=int(data.get("num_turns") or 0), raw=data,
        )


def _is_error(data: dict) -> bool:
    return bool(data.get("is_error")) or data.get("subtype") not in (None, "success")


def _join(texts: list) -> str:
    return "\n\n".join(t.strip() for t in texts if isinstance(t, str) and t.strip())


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
            note_meter(self.state_dir, ev)
            return
        if kind not in ("assistant", "user") or ev.get("parent_tool_use_id"):
            return                                             # a subagent's words are not the breath's
        msg = ev.get("message") or {}
        blocks = msg.get("content")
        blocks = [b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
        if kind == "assistant":
            self.began = True
            m = msg.get("model")
            if m and not m.startswith("<") and m not in self.models:
                self.models.append(m)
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

    def result(self, code: int, err: str, asked: str, sid: str) -> Result:
        if not self.good and (self.failure is not None or not self.results):
            said = f"{self.failure or ''}\n{err}"
            if IN_USE_RE.search(said):
                raise SessionInUse(said[-300:])
            if NO_SESSION_RE.search(said):
                raise SessionMissing(said[-300:])
            # stderr is asked only when the CLI gave no reason: a tool server's own "failed to authenticate" lands there
            why = _why(self.failure or err, f"claude exit {code}: {said.strip()[-600:] or 'no reason given'}")
            why.began = bool(self.models)
            if type(why) is not BreathError:
                raise why
            if not self.began and self.failure is None:
                raise StreamFailed(f"exit {code}: {err[-300:].strip() or 'no output'}")
            raise why
        if self.failure is not None:
            log.warning("a later turn of the breath failed after a good answer: %s", self.failure[:300])
        last = self.results[-1]
        return Result(
            text=_join(self.good), ok=True, session_id=last.get("session_id") or sid,
            model=self.models[-1] if self.models else asked, usage=self.usage,
            cost_usd=max(float(r.get("total_cost_usd") or 0) for r in self.results),
            turns=sum(int(r.get("num_turns") or 0) for r in self.results), raw=last, models=self.models,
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


def answers(cfg: Config, model: str) -> bool:
    """Does the mind answer a bare question, in a session of its own? Asked when one breath keeps ending in the words
    of a cap or an outage, to tell a mind that is away from a breath that always fails (Body.whose_fault)."""
    try:
        return bool(housekeeping(cfg, "Reply with the one word: here", "You answer one question.", allowed_tools="Read",
                                 max_turns=1, timeout=180, effort="low", model=model).text.strip())
    except Exception as e:  # noqa: BLE001
        log.info("the mind did not answer a bare question: %s", str(e)[:200])
        return False


def housekeeping(cfg: Config, prompt: str, system: str, *, allowed_tools: str = "Read,Write,Glob,Grep",
                 max_turns: int = 24, timeout: int = 1800, effort: str = "medium", model: str | None = None) -> Result:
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
        "--model", model or cfg.housekeeping_model,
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
    try:
        proc = subprocess.run(args, input=prompt.encode("utf-8"), capture_output=True, timeout=timeout,
                              cwd=str(workdir), env=env)
    except OSError as e:
        raise _not_started(e) from e
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise _why((err or out)[-600:], f"housekeeping exit {proc.returncode}: {(err or out)[-600:]}")
    text = data.get("result") or ""
    if data.get("is_error") or data.get("subtype") not in (None, "success"):
        raise _why(text or err, f"housekeeping {data.get('subtype')}: "
                   f"{(text or err or '(no detail)')[-600:]} [turns={data.get('num_turns')}]")
    return Result(text=text, ok=True, session_id=data.get("session_id", ""), model=cfg.housekeeping_model,
                  usage=data.get("usage") or {}, cost_usd=float(data.get("total_cost_usd") or 0),
                  turns=int(data.get("num_turns") or 0), raw=data)
