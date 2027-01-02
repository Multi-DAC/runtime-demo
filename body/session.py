"""The agent's session, whichever engine runs it.

One session per day. Every breath resumes it. The body never sees the identity: the session's working directory is the
self tree, and the CLI reads the boot file there. The engine (body/engines/) runs a turn; what is kept here is the
session's story: its id, how many breaths, how full it is, when it closes and why.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from datetime import datetime

from . import engines, orders, parts, skills
from .config import Config
from .engines.base import (BreathError, CapError, Engine, OutageError, Result, SessionInUse, SessionMissing,  # noqa: F401
                           TimeLimit, Turn)
from .midbreath import Mail
from .state import State

log = logging.getLogger("body.session")

# A context this much smaller than the last breath's has been compacted. Asked only where no hook says so.
SHRUNK_TO, SHRUNK_FROM = 0.4, 50_000
POISONED = 2      # the same failure this many times in a row: it may be something in the session, so a new one is opened


class Session:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.engine: Engine = engines.find(cfg.engine)(cfg)
        self.path = cfg.state_dir / "session.json"
        self.state = self._load()
        was = self.state.get("engine", "claude_code")         # before there were engines, it was that one
        if self.state and was != self.engine.name:
            # One CLI can't resume another's session. The home is the same, so the next orientation carries on from it. This
            # comes before anything looks at the session's age or size: the new mind must not be asked for its handoff.
            self.rotate(f"the engine changed from {was} to {self.engine.name}")
            try:
                skills.gather(cfg.home, self.engine)
            except OSError as e:
                log.error("the skills could not all be brought over: %s", e)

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
        """The open session's id, opening one if there is none. "" for a new session that the CLI will name."""
        if not (self.state.get("id") or self.state.get("started_at")):
            self.state = {
                "id": str(uuid.uuid4()) if self.engine.can.names_sessions else "",
                "engine": self.engine.name,
                "created": False,
                "started_at": datetime.now().isoformat(timespec="seconds"),
                "day": datetime.now().date().isoformat(),
                "breaths": 0,
                "last_breath_at": None,
            }
            self._save()
            log.info("new session %s", self.state["id"] or f"(named by {self.engine.cli})")
        return self.state["id"]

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
    def breathe(self, prompt: str, *, kind: str, label: str, effort: str | None = None,
                timeout: int | None = None, model: str | None = None, mail: Mail | None = None) -> Result:
        """Run one turn in the persistent session. Raises CapError / OutageError / BreathError."""
        self.ensure()
        model = model or self.cfg.self_model
        effort = effort or (self.cfg.effort_conversation if kind == "conversation" else self.cfg.effort_drive)
        if timeout is None:
            timeout = self.cfg.breath_timeout_conversation if kind == "conversation" else self.cfg.breath_timeout_drive

        def attempt(resume: bool) -> Result:
            if not resume and self.engine.can.names_sessions:
                # The CLI writes the transcript as it starts, so the session is real from here on whether or not this
                # breath comes back. Record that before the call rather than after it: a breath that caps, crashes, or
                # is killed with the machine would otherwise leave the state claiming the session was never made, and
                # the next try is refused as "already in use". If the transcript turns out never to have been written,
                # SessionMissing rotates instead.
                self.state["created"] = True
                self._save()
            before, self.engine.at_work = self._orientation(not resume, model), model          # what is written down says with which mind
            return self.engine.turn(Turn(prompt=f"{before}\n\n---\n\n{prompt}" if before else prompt, mind=model, effort=effort,
                                         session=self.state.get("id") or "", new=not resume,
                                         timeout=timeout or None,        # 0 means no limit: a breath runs until Agent is done
                                         mail=mail))

        started = datetime.now()
        try:
            try:
                res = attempt(bool(self.state.get("created")))
            except SessionInUse:
                # State lost track of a session that does exist. One with breaths behind it is
                # resumed; a stub holds nothing worth keeping, so it is left behind.
                if self.state.get("breaths"):
                    log.warning("session %s already exists; resuming it", self.id)
                    res = attempt(True)
                else:
                    log.warning("session %s already exists but holds no runs; starting a fresh one", self.id)
                    self.rotate("stranded before its first breath")
                    self.ensure()
                    res = attempt(False)
            except SessionMissing:
                log.warning("session %s missing on resume; starting a fresh one", self.id)
                self.rotate("missing on resume")
                self.ensure()
                res = attempt(False)
        except BreathError as e:
            self._failed(e)
            raise
        res.asked = model
        compacted = self._took(res)
        self.state["last_kind"], self.state["last_label"] = kind, label
        self._save()
        log.info("breath %s/%s ok=%s turns=%s cache_read=%s create=%s out=%s context=%s mind=%s %.0fs%s",
                 kind, label, res.ok, res.turns, res.usage.get("cache_read_input_tokens"),
                 res.usage.get("cache_creation_input_tokens"), res.usage.get("output_tokens"), res.context,
                 "+".join(res.models) or "?", (datetime.now() - started).total_seconds(), " (compacted)" if compacted else "")
        return res

    def bearing(self, message: str) -> str:
        """What the memory holds that may bear on a message of Operator's, to go with it; each memory once in a session."""
        if not parts.on("recall"):
            return ""
        try:
            from memory_mcp import unasked
            self.ensure()
            had = self.state.get("recalled", [])
            if not (found := unasked.bearing(message, had, self.state["started_at"])):
                return ""
            self.state["recalled"] = had + [f["ref"] for f in found]
            self._save()
            return "\n\n" + unasked.in_words(found)
        except Exception:  # noqa: BLE001 — never worth a message
            log.exception("the look into the memory for a message failed")
            return ""

    def _took(self, res: Result) -> bool:
        """What a good breath says about its session. Returns whether the context was found compacted."""
        s = self.state
        if not self.engine.can.names_sessions:
            s["id"] = res.session_id or s.get("id") or ""
        s["created"] = True
        s["breaths"] = s.get("breaths", 0) + 1
        s["last_breath_at"] = datetime.now().isoformat(timespec="seconds")
        s.pop("failing", None)
        s.pop("orient", None)
        before, shrunk = s.get("context") or 0, False
        if res.context:
            s["context"] = res.context
            shrunk = (not self.engine.can.says_compacted and before >= SHRUNK_FROM and res.context < before * SHRUNK_TO)
        if self.engine.can.says_compacted:
            was, s["compactions"] = s.get("compactions", 0), self._told_of_compactions()
            if s["compactions"] > was:
                s.pop("recalled", None)        # what had been shown is gone with the rest
                if not self.engine.can.hook_speaks:
                    s["orient"] = True
        if shrunk:
            s.pop("recalled", None)
            s["compactions"] = s.get("compactions", 0) + 1
            s["orient"] = True              # the next prompt opens with the short orientation a hook would have given
        return shrunk

    def _told_of_compactions(self) -> int:
        """How often hooks/pre_compact.py was run in this session."""
        try:
            return (self.cfg.state_dir / "compactions.jsonl").read_text(encoding="utf-8").count(f'"{self.id}"')
        except OSError:
            return 0

    def _failed(self, e: BreathError) -> None:
        """What a failed breath says about its session.

        A session that has never been breathed in holds nothing to keep, and what its transcript does hold is the
        refusal that just failed: a turn Agent would resume as its own words. The retry starts clean. And a session in
        which breaths keep failing in the same words may itself be what is wrong (a prompt grown too long, a file the
        service refuses each time it is sent again), so the next try gets a new one. Its orientation has the handoff
        and all that the daily log holds since."""
        if not self.state.get("breaths"):
            self.rotate("failed before its first breath")
            return
        if isinstance(e, (CapError, OutageError, TimeLimit)):
            return
        said = re.sub(r"[0-9a-f-]{12,}|\d+", "#", " ".join(str(e).split()))[:300]
        was = self.state.get("failing") or {}
        n = was.get("times", 0) + 1 if was.get("said") == said else 1
        if n >= POISONED:
            log.warning("the same failure %d times in a row; the next run opens a new session", n)
            self.rotate(f"{n} breaths in a row failed in the same words: {said[:120]}")
            return
        self.state["failing"] = {"said": said, "times": n}
        self._save()

    def _orientation(self, fresh: bool, mind: str = "") -> str:
        """What goes before the prompt of a session's first breath, and of the first one after a compaction that no hook
        told of. The body puts it there itself rather than leave it to a SessionStart hook: Claude Code passes on 10,000
        characters of what a hook says, and of anything longer the mind sees a short preview."""
        if not fresh and not self.state.get("orient"):
            return ""
        try:
            from .boot import compose
            return compose(after_compaction=not fresh, mind=mind)
        except Exception as e:  # noqa: BLE001
            log.exception("the orientation failed to compose")
            return f"# Orientation failed to compose ({type(e).__name__}: {e}).\nRead memory/handoff.md yourself and use the timeline tool."

    def full(self) -> str | None:
        """Why this session should be closed now, after a handoff, or None. A session that has been compacted again and
        again remembers summaries of summaries; the handoff and the day's log say it better."""
        c, s = self.cfg, self.state
        if c.rotate_at_tokens and (s.get("context") or 0) >= c.rotate_at_tokens:
            return f"its context reached {s['context']:,} tokens"
        if c.rotate_after_compactions and s.get("compactions", 0) >= c.rotate_after_compactions:
            return f"it was compacted {s['compactions']} times"
        return None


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
    """A throwaway session that is NOT Agent (Engine.clerk). `allowed_tools` and `max_turns` hold where the CLI has such
    limits; what a clerk may write is held everywhere, by hooks/housekeeping_guard.py."""
    res = engines.find(cfg.engine)(cfg).clerk(prompt, system, mind=model or cfg.housekeeping_model, effort=effort,
                                              tools=allowed_tools, max_turns=max_turns, timeout=timeout)
    try:
        with State(cfg.state_dir) as db:
            orders.note_clerk(db, datetime.now().date().isoformat(), res.usage or {})
    except sqlite3.Error as e:
        log.warning("what a background job has used could not be noted: %s", e)
    return res
