"""The body's main loop.

  a thread for each channel: what Operator writes -> inbox (persisted before its mark advances)
  main thread:   drain inbox -> due drives -> one breath at a time -> rotate at handoff

Exit codes for scripts/start.py:  0 clean stop · 2 refused (another body holds the lock) · other = crash.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
# Run as `python body/main.py` (scripts/start.py), sys.path[0] is body/, so body/secrets.py shadows
# the stdlib `secrets` for everything imported below: edge_tts/drm.py needs secrets.token_hex, and
# voice messages fail with "module 'secrets' has no attribute 'token_hex'" otherwise.
# The script directory is not a package root; drop it.
_BODY = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _BODY]
sys.path.insert(0, str(RUNTIME))

from body import approvals, bearings, boot, channels, daylog, housekeeping, manner, orders, parts, paths, procs, proposals, settings, side, standing, store, sync  # noqa: E402
from body.channels import Channel, Channels, Heard  # noqa: E402
from body.config import Config, load  # noqa: E402
from body.machine import only_mine  # noqa: E402
from body.midbreath import Mail  # noqa: E402
from body.outage import Outage, plain, signin_notice, tell  # noqa: E402
from body.outbox import Outbox  # noqa: E402
from body.owed import stamp  # noqa: E402
from body.secrets import redacted  # noqa: E402
from body.scheduler import RETRY_AFTER, Drive, Scheduler  # noqa: E402
from body.session import BreathError, CapError, OutageError, Session, answers  # noqa: E402
from body.state import State  # noqa: E402
from memory_mcp import index  # noqa: E402

log = logging.getLogger("body")
TAKE_IN_TRIES = 5            # an update that breaks the body this often is passed over, and Operator is told
AWAY_DAYS = 30               # a mind that hasn't run here for so long is left a letter, as a new one is
HANDOVER_S = 600             # so long is a mind of another program waited for, before the next one takes over
NEW_DAY_HOUR = 4          # a session older than today rotates after this hour if no handoff closed it
CAP_NOTICE_EVERY = timedelta(hours=6)
INBOUND_NOTICE_EVERY = timedelta(hours=1)   # a channel that comes and goes must not turn into a stream of alerts
UNREAD_NOTICE_S = 60      # a message the running breath has not read by then: one line says it is in a long step
REPLY_AGAIN_AFTER = (1, 5)  # minutes before a message whose breath failed is tried again; after the last it is closed
ASK_FROM = 3              # the same breath has met a cap or an outage this often: look whose fault it is (whose_fault)
APART = (15, 30, 60)      # minutes one waits by itself when that can't be told yet; the last repeats
BROKE_OFF = ("\n\n(A breath for this broke off a moment ago. Whatever it had done stands: check before doing it "
             "again.)")
STUCK_S = 3600            # between breaths, no step takes this long: the heartbeat stops, and the pilot light starts a new body
INBOX_SETTLE_S = 3        # a message that the sender's app split, or a burst, lands within this; read it whole
ALARM_EVERY_S = 240
TYPING_S = 4.5            # how often "is typing" is said again while an answer is being written; Telegram shows it for five seconds


def setup_logging(state_dir: Path) -> None:
    class Discreet(logging.Formatter):
        """A failed request's error holds its address, and an address can hold a key, as Telegram's do."""
        def format(self, record):
            return redacted(super().format(record))
    fmt = Discreet("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(state_dir / "body.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[fh, sh])
    logging.getLogger("httpx").setLevel(logging.WARNING)


# ------------------------------------------------------------------ sole actor
def take_lock(state_dir: Path) -> Path | None:
    lock = state_dir / "body.lock"
    pid = procs.lock_holder(state_dir)
    if pid and pid != os.getpid():
        print(f"[REFUSING TO START] another runtime holds {lock} (pid {pid})", file=sys.stderr)
        return None
    procs.write_lock(lock)
    return lock


# ------------------------------------------------------------------ helpers
SYNC_FAILED = ("ADD FAILED", "commit failed", "PUSH FAILED", "sync error")
sync_note = ""         # set by Body.note_sync while the self sync is failing; every header carries it
postbox_note = ""      # set by Body.note_postbox while a file in the post box has not been in a breath's header
guard_note = ""        # set by Body.guard_was_there while commands ran in the last breath that the guard did not see
tools_note = ""        # set by Body.tools_were_there while the breath before had none of the body's own tools
memory_note = ""       # set by Body.watch_memory while one process holds more memory than the alarm allows


def header(now: datetime, source: str) -> str:
    post = f" · {postbox_note}" if postbox_note else ""
    warn = f" · {sync_note}" if sync_note else ""
    mem = f" · {memory_note}" if memory_note else ""
    tools = "".join(f" · {note}" for note in (tools_note, guard_note) if note)
    return f"[{now.strftime('%Y-%m-%d %a %H:%M')} · Day {index.day_number(now.date())} · {source}{post}{warn}{mem}{tools}]"


def postbox_text(names: list[str]) -> str:
    """The header's words for files waiting in the post box. Another agent chose the names, so only letters,
    digits, dot, dash, underscore and space pass: a name cannot close the header's bracket or add a line."""
    if not names:
        return ""
    shown = ", ".join(re.sub(r"[^\w.\- ]", "?", n)[:80] for n in names[:2])
    more = f" +{len(names) - 2} more" if len(names) > 2 else ""
    return f"post box: {len(names)} new ({shown}{more})"


def where(rows: list[dict]) -> str:
    """Where these messages were written, in the channels' own names."""
    return " and ".join(dict.fromkeys(channels.label(m.get("channel") or "") or "a message" for m in rows))


def compose_inbox_prompt(pending: list[dict], now: datetime) -> tuple[str, str]:
    """One prompt for everything unanswered. Several messages are shown in order with their times."""
    sender = f"{where(pending)} from {pending[0]['sender']}"
    if len(pending) == 1:
        m = pending[0]
        late = ""
        try:
            if now - datetime.fromisoformat(m["received"]) > timedelta(minutes=10):
                late = f" (received {m['received'][11:16]}, answered late)"
        except ValueError:
            pass
        return f"{header(now, sender + late)}\n\n{m['text']}", f"msg {m['id']}"
    parts = [f"[{m['received'][11:16]}] {m['text']}" for m in pending]
    prompt = (f"{header(now, f'{sender}, {len(pending)} messages since your last reply')}\n\n"
              + "\n\n".join(parts))
    return prompt, f"msgs {pending[0]['id']}-{pending[-1]['id']}"


def compose_mid_breath(rows: list[dict], how_to_answer: str, now: datetime) -> str:
    """What a running breath is handed: Operator's words under a header of their own, then where an answer goes."""
    parts = [r["text"] if len(rows) == 1 else f"[{r['received'][11:16]}] {r['text']}" for r in rows]
    return (f"{header(now, f"{where(rows)} from {rows[0]['sender']}, while you are working")}\n\n"
            + "\n\n".join(parts) + f"\n\n{how_to_answer}")


@contextmanager
def may_fail(what: str):
    """For the steps after a breath: one that fails is logged, and the breath still counts as having run."""
    try:
        yield
    except Exception:  # noqa: BLE001
        log.exception("%s failed; carrying on", what)


def in_quiet_hours(cfg: Config, now: datetime) -> bool:
    """Asked anew each time, for they can be set on the page while the body runs."""
    (start, end), h = settings.quiet_hours((cfg.quiet_start, cfg.quiet_end)), now.hour
    return start <= h < end if start <= end else h >= start or h < end


class Halted(BreathError):
    """Operator said /stop. It is not tried again."""


class Body:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.session = Session(cfg)
        self.scheduler = Scheduler([cfg.drives_file, cfg.home / "drives.json"], cfg.state_dir)
        self.channels = Channels(cfg)                # where Operator writes, and is written to
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.last_cap_notice: datetime | None = None
        self.last_inbound_notice: dict[str, datetime] = {}
        self.owed = self.scheduler.owed              # how each thing that is owed a breath has fared (body/owed.py)
        self.closed: dict[int, str | None] = {}      # done with, and the inbox could not be written yet to say so
        self.last_good = ""                          # when a breath last got through
        self.settled: tuple[tuple | None, list, bool] = (None, [], False)    # a message and the verdicts in it, given once
        self.taking = threading.Lock()               # the channels are heard at the same time, and taken in one by one
        self.signin_told: str | None = None          # the last line about the sign-in's end, if it could not be written
        self.outage: Outage | None = None            # set while the mind can't be reached (body/outage.py)
        self.outage_told: set[str] | None = None     # the kinds Operator has had a line about; kept over a restart
        self.outbox = Outbox(cfg.state_dir)          # replies on their way to him
        self.changed = store.Kept(cfg.state_dir / "runtime_changed.json", {}, lambda found, have: {**found, **have})
        self.sync_failures = 0
        self.exit_code = 0
        self.busy: tuple[str, str] | None = None      # (kind, label) while a breath runs
        self.busy_notified = False
        self.halted: tuple[str, str] | None = None    # the breath that Operator has stopped, as it stood in `busy`
        self.halted_to = 0                            # the last message in the inbox at that moment
        self.stopped_note = ""                        # for the next breath, which reads on in the same session
        self.limit_told = ""                          # the day on which Operator heard that the limit is reached
        self.clerical = False                         # a script or a clerk runs; each has a time limit of its own
        self.moved = time.monotonic()                # when the main loop last got somewhere
        self.mail: Mail | None = None                # Operator's messages for the breath that is running
        self.read_unanswered: set[int] = set()       # read by a breath that ended without answering them
        self.last_exchange_at: datetime | None = None
        self.msg_hold_until: datetime | None = None
        self.called = -ALARM_EVERY_S
        self.heavy_told: dict[tuple[int, int | None], int] = {}   # (pid, created) -> bytes when last reported

    def _side_loop(self) -> None:
        """What a breath gives out begins at once, and as a child of the body, so that it doesn't end with that breath."""
        while not self.stop.wait(0.5):
            with may_fail("starting a side job"):
                side.start_waiting(self.cfg.state_dir)

    def _heartbeat_loop(self) -> None:
        while not self.stop.is_set():
            self.heartbeat()
            self.watch_memory()
            self.stop.wait(30)

    def watch_memory(self) -> None:
        """Report a process that has committed more memory than the alarm allows: once to Operator, once in
        the daily log, and in every breath's header until it ends; again if it doubles. Run from the heartbeat
        thread, so a breath of any length cannot hide it: one runaway script can make every tool time out for
        hours before anyone reads the process table. Stopping it is never the body's: the process may be another agent's or Operator's."""
        global memory_note
        gb = 2 ** 30
        if self.cfg.memory_alarm_gb <= 0:
            return
        try:
            found = procs.heavy(self.cfg.memory_alarm_gb * gb)
            for pid, exe, n, born in found:
                if n < 2 * self.heavy_told.get((pid, born), 0):
                    continue
                self.heavy_told[(pid, born)] = n
                chain = procs.ancestors(pid)
                ours = ("It belongs to Agent's runtime." if os.getpid() in [p for p, _ in chain] else
                        "It doesn't belong to Agent's runtime (a job Agent detached would also read this way).")
                under = ", ".join(e for _, e in chain[1:4]) or "no parent still running"
                text = (f"memory: {exe} (pid {pid}) has committed {n / gb:.0f} GB, over the {self.cfg.memory_alarm_gb} GB "
                        f"alarm. Its parents: {under}. {ours} Nothing has been stopped.")
                daylog.append("body", text)
                log.warning(text)
                # its own thread: a slow send must not hold the heartbeat (see body/voice.py)
                threading.Thread(target=self.channels.send, args=("[runtime] " + text,), daemon=True).start()
            for key in [k for k in self.heavy_told if not procs.running(*k)]:
                del self.heavy_told[key]      # kept while it runs: one hovering at the alarm is reported once
                daylog.append("body", f"memory: pid {key[0]} has ended")
            memory_note = ("memory: " + ", ".join(f"{exe} pid {pid} at {n / gb:.0f} GB" for pid, exe, n, _ in found[:2])
                           if found else "")
        except Exception:  # noqa: BLE001
            log.exception("memory watch failed")

    def _effort_pref(self) -> str | None:
        return settings.chosen(self.cfg.state_dir, "effort").get("level")

    def _model_pref(self) -> str | None:
        row = settings.chosen(self.cfg.state_dir, "model")
        return row.get("model") if row.get("engine", "claude_code") == self.session.engine.name else None

    def _new_messages(self, known: set[int]) -> tuple[list[dict], bool]:
        """Operator's unanswered messages the running breath has not been handed, and whether a burst has finished."""
        rows = [m for m in self._pending() if m["id"] not in known
                and not self.owed.get(f"message {m['id']}").get("alone")       # that one gets a breath of its own
                and not self.owed.waits(f"message {m['id']}", datetime.now())]
        newest = max((datetime.fromisoformat(m["received"]) for m in rows), default=datetime.min)
        return rows, (datetime.now() - newest).total_seconds() >= INBOX_SETTLE_S

    def _answered_mid_breath(self, ids: list[int], how: str) -> None:
        self.close(ids)
        self.last_exchange_at = datetime.now()
        log.info("message(s) %s %s", ids, how)

    def _breathe(self, prompt: str, *, kind: str, label: str, effort: str | None = None, in_hand: list[int] | None = None, mind: str = ""):
        """One breath as the self, falling back to the fallback mind if the self's is capped. `mind`: this one is asked, and no other will do."""
        effort = self._effort_pref() or effort   # Agent's own settings outrank the drive's
        model = mind or self._model_pref() or self.cfg.self_model
        self.install_guard()
        with may_fail("the look at what has changed in the runtime"):
            self.watch_runtime()
        with may_fail("keeping how the agent talks"):
            self.keep_manner(model)
        kw = {}
        if self.cfg.stream and self.session.engine.can.hears:
            kw["mail"] = self.mail = Mail(kind, in_hand or [], self._new_messages,
                                          lambda rows, how: compose_mid_breath(rows, (self.session.bearing("\n".join(r["text"] for r in rows))
                                                                                      + "\n\n" + how).lstrip(), datetime.now()),
                                          self._answered_mid_breath)
        self.busy = (kind, label)
        self.busy_notified = False
        self.heartbeat()
        began = time.time()
        if self.stopped_note:
            prompt, self.stopped_note = f"({self.stopped_note})\n\n{prompt}", ""
        if not mind:
            with may_fail("where things stand, for another mind"):
                prompt = self.taken_over(prompt, model)
        stood_in = False
        try:
            try:
                res = self.session.breathe(prompt, kind=kind, label=label, effort=effort, model=model, **kw)
            except CapError as e:
                fb = self.cfg.fallback_model
                if not fb or fb == model or mind:
                    raise
                log.warning("usage cap on %s; retrying this run on %s", model, fb)
                if self.mail:
                    self.mail.start_again()
                try:
                    res = self.session.breathe(prompt + (BROKE_OFF if e.began else ""), kind=kind, label=label,
                                               effort=effort, model=fb, **kw)
                    stood_in = True
                except BreathError as e2:
                    e2.began = e2.began or e.began
                    raise
            self.last_good = stamp(datetime.now())
            if not mind:
                with may_fail("noting which mind was chosen"):
                    boot.note_chosen(self.cfg.state_dir, model, came=not stood_in)            # not the one that is chosen by now: that one hasn't been here yet
            self.tools_were_there(began, label)
            with may_fail("the look at the guard"):
                self.guard_was_there(began, label)
            with may_fail("the look at the mind"):
                self.watch_mind(model or manner.plain(res.model or ""))
            with may_fail("noting that the mind is back"):
                self.owed.mind_is_back()
                self.scheduler.awake()
                self.outage_over()
            return res
        except Exception as e:
            if self.halted is self.busy:        # however a program that was killed looks to its engine
                raise Halted("stopped by Operator") from e
            raise
        finally:
            self.busy, self.moved = None, time.monotonic()
            self.heartbeat()
            if self.mail:
                self.read_unanswered |= {i for i, read in self.mail.left_over().items() if read}
            self.mail = None

    # ---------------------------------------------------------- liveness + requests
    def watch_runtime(self) -> None:
        """The guard is no wall: a script that the agent runs can write where its tools may not. So Operator is told, once
        for each state of a file, what in the runtime is not as it was committed."""
        now = None if paths.ruled("AGENT_WATCH_RUNTIME", "1") == "0" else sync.uncommitted(self.cfg.runtime)
        if now is None or now == self.changed.data:
            return
        new = sorted((f for f, held in now.items() if self.changed.data.get(f) != held and (f != ".env" or f in self.changed.data)),
                     key=lambda f: (not approvals.watched(f), f))             # what keeps the agent in bounds comes first, so that it can't be buried
        self.changed.data = now
        self.changed.save()
        if new:
            names = ", ".join(new[:30]) + (f" and {len(new) - 30} more" if len(new) > 30 else "")
            log.warning("not as committed: %s", names)
            self.outbox.add(f"[runtime] Changed in the runtime and not committed: {names}. If that was you, all is well. If not, look at it "
                            f"(git -C {self.cfg.runtime} diff) before the runtime starts again.", datetime.now(), notice=True)

    def install_guard(self) -> None:
        """The files that tell the CLI about its guard and its tools lie partly in the home. They are looked at before
        every breath and written again if they are not as they should be: without them it would run with no guard, and say
        nothing. If that can't be done now, the breath waits."""
        try:
            wrote = self.session.engine.install()
        except OSError as e:
            raise OutageError(f"what {self.session.engine.cli} reads about its guard could not be written: {e}", "program") from e
        if wrote:
            log.warning("written for %s: %s", self.session.engine.cli, ", ".join(wrote))

    def tools_were_there(self, began: float, label: str) -> None:
        """The CLI starts the body's tool server anew for each breath, and the server signs in (memory_mcp/server.py). If
        it did not, the mind had no memory, no messages and no wake-ups, and the CLI need not say so. A mind may then
        find other tools of the same names, or none, and report what they "answered" either way. (An engine without a guard is
        one without tools: the stub.)"""
        global tools_note
        sign = self.cfg.state_dir / "tool_server.json"
        try:
            there = not self.session.engine.can.guards or sign.stat().st_mtime >= began - 2
        except OSError:
            there = False
        if not there and not tools_note:
            with may_fail("the daily log"):
                daylog.append("body", f"the body's own tools did not start in {label}: whatever that breath says it did with them did not happen. "
                                      "scripts/configure.py may say why")
        if there and tools_note:
            with may_fail("the daily log"):
                daylog.append("body", "the body's own tools are back")
        tools_note = "" if there else "YOUR OWN TOOLS DID NOT START last time: what you did with them did not happen; try one before you rely on it"

    def guard_was_there(self, began: float, label: str) -> None:
        """A CLI may stop calling its hooks: an update does it, a setting, a flag of its own. Nothing else would show it, for what
        a guard lets through looks like what no guard has seen. So the record of the breath is held against the guard's own mark."""
        global guard_note
        engine = self.session.engine
        if not engine.can.guards or (row := _newest_command(engine, self.cfg.home, began, self.session.id or "")) is None:
            return
        try:
            there = (self.cfg.state_dir / "guard_seen").stat().st_mtime >= began - 2
        except OSError:
            there = False
        if not there and not guard_note:
            daylog.append("body", f"THE GUARD WAS NOT ASKED in {label}, though commands ran ({row[:80]})")
            self.outbox.add(f"[runtime] The guard was not asked in the last run, though commands ran in it: {engine.cli} does not call its hooks any more, "
                            f"after an update perhaps. Until it does, nothing keeps the agent from changing its own runtime. scripts/check_engine.py "
                            f"{engine.name} tells more.", datetime.now(), notice=True)
        elif there and guard_note:
            daylog.append("body", "the guard is asked again")
        guard_note = "" if there else "THE GUARD WAS NOT ASKED last time: Operator knows; do nothing that it would refuse"

    def maybe_hand_over(self, now: datetime) -> None:
        """Another mind has been chosen, and it has never run here, or not for a month: the one before it gets a last breath first (body/manner.py). It is
        asked once. If that fails, for whatever reason, nothing waits for it: it may have been left because it can't be reached."""
        engine, new = self.session.engine, self._model_pref() or self.cfg.self_model
        with State(self.cfg.state_dir) as db:
            was, its, to = db.get("mind"), db.get("mind_engine") or engine.name, f"{engine.name}:{new}"
            here = its == engine.name
            if here and new == was and db.get("handed_over"):        # it stays after all, so the next choice is another matter, also one of the same mind
                db.set("handed_over", "")
            if not was or here and new in ("", was) or db.get("handed_over") == to or not parts.on("manner"):
                return
            if new in json.loads(db.get("minds") or "[]") and (bearings.days_away(self.cfg.state_dir, new, now.date()) or 0) < AWAY_DAYS:
                return
            db.set("handed_over", to)
        rows, words = manner.offered(self.cfg.home, self.cfg.state_dir, was), new or f"another one, by {engine.cli}"
        prompt = manner.ask(self.cfg.home, rows, was, words, now, handoff=here)
        daylog.append("body", f"the mind is to change from {was} to {words}; {was} is asked for a letter to it, and for what sounds most like Agent")
        try:
            if here:
                self.archive_handoff(now, stamp_time=True)
                res = self._breathe(f"{header(now, 'drive: handover')}\n\n{prompt}", kind="drive", label="handover", effort="medium", mind=was)
                self.record(res, "drive", "handover")
                said = res.text
            else:
                said = self._said_by_another(its, was, prompt)
        except Halted:
            self.on_halted("handover")
            return
        except Exception as e:  # noqa: BLE001
            log.warning("%s could not be asked before it went: %r", was, e)
            daylog.append("body", f"{was} could not be asked: {str(e)[:200]}")
            return
        wrote = manner.took(self.cfg.home, said, rows, was, words, now)
        daylog.append("body", f"kept from {was}: {', '.join(f.as_posix() for f in wrote) or 'nothing, since its answer had not the form that was asked for'}")
        if here:
            self.session.rotate(f"the mind changes from {was} to {new}")          # the next one begins with the handoff, the letter and the exchanges

    def hand_over_first(self) -> None:
        """Before anything that another mind would be the first to do: a run in this same pass may have chosen it."""
        if not self.asleep() and not self.holds():
            with may_fail("the last breath of the mind that goes"):
                self.maybe_hand_over(datetime.now())

    def taken_over(self, prompt: str, mind: str) -> str:
        """In the middle of a session, a mind that has been here before takes over without a handoff. What it knew is as old as its last day, so it is shown what is
        on record; a new session's orientation has that by itself (body/boot.py)."""
        if not self.session.state.get("breaths") or not (was := boot.changed_from(self.cfg.state_dir, mind)):
            return prompt
        return f"{boot.NEW_MIND.format(was=was)}\n\n{bearings.view(self.cfg.home, self.cfg.state_dir)}\n\n---\n\n{prompt}"

    def _said_by_another(self, engine: str, mind: str, prompt: str) -> str:
        """What a mind of another program answers, as the agent, in a copy of its home: only one program at a time is set up for the home itself."""
        from dataclasses import replace

        from body import engines, exam
        if engine not in engines.NAMES or (todo := engines.find(engine)(replace(self.cfg, engine=engine, program="")).todo()):
            raise BreathError(f"{engine} is not ready: {'; '.join(todo) if engine in engines.NAMES else 'there is no such engine'}")
        self.busy = ("drive", "handover")
        try:
            with tempfile.TemporaryDirectory(prefix="handover-", ignore_cleanup_errors=True) as tmp:
                exam.unpack(self.cfg.home, exam.newest(self.cfg.home), Path(tmp) / "home")
                got = exam.sit({"home": str(Path(tmp) / "home"), "engine": engine, "mind": mind, "say": prompt, "effort": "medium", "plainly": True},
                               self.session.engine.started, HANDOVER_S)
            if self.halted is self.busy:
                raise Halted("stopped by Operator")
            if "said" not in got:
                raise BreathError(got.get("broke", "no answer"))
            return got["said"]
        finally:
            self.busy, self.moved = None, time.monotonic()

    def keep_manner(self, model: str) -> None:
        """Before another mind speaks for the first time: what the last one wrote is what Operator knows the agent by. Where that one could be asked, it
        has chosen already, and this does nothing."""
        with State(self.cfg.state_dir) as db:
            was, its = db.get("mind"), db.get("mind_engine") or self.session.engine.name
        if was and (model and was != model or its != self.session.engine.name) and parts.on("manner") and manner.keep(self.cfg.home, self.cfg.state_dir, was):
            log.info("how the agent talked with %s is kept in %s", was, manner.FILE)
            daylog.append("body", f"the mind is to change from {was} to {model or self.session.engine.cli}; some exchanges from before are kept in {manner.FILE.as_posix()}")

    def watch_mind(self, model: str) -> None:
        """Said once for each new mind: which of the body's parts it needs is not known yet."""
        with State(self.cfg.state_dir) as db:
            was = db.get("mind")
            if model and db.get("mind_engine") != self.session.engine.name:
                db.set("mind_engine", self.session.engine.name)
            if not model or was == model:
                return
            db.set("mind", model)
            db.set("handed_over", "")                            # the change has happened; the next one is another matter, also one to the same mind
            known = {*json.loads(db.get("minds") or "[]"), was}
            db.set("minds", json.dumps(sorted(filter(None, {*known, model}))))
        if was:
            log.info("the mind changed from %s to %s", was, model)
            daylog.append("body", f"the mind changed from {was} to {model}")
            if model not in known and not parts.tried(model):
                letter = manner.newest_letter(self.cfg.home, datetime.now())
                left = f" {was} has left a letter for it: {letter[0].as_posix()}." if letter and letter[1].get("from") == manner.plain(was) else ""
                self.outbox.add(f"[runtime] The model is now {model}; it was {was}.{left} scripts/exam.py shows how much of itself the agent has kept (on the page: Settings), "
                                f"and scripts/trial.py which prompt aids this one can do without.", datetime.now(), notice=True)

    def sound_alarm_clock(self) -> None:
        """Every few minutes the body calls an address of Operator's (AGENT_ALARM_URL) at a service that raises the alarm when the
        calls stop. Nothing that runs here could tell them that this computer is off."""
        if time.monotonic() - self.called < ALARM_EVERY_S or not (url := paths.ruled("AGENT_ALARM_URL")):
            return
        self.called = time.monotonic()

        def call() -> None:
            import httpx
            try:
                httpx.get(url, timeout=20).raise_for_status()
            except Exception as e:  # noqa: BLE001
                log.warning("the alarm clock could not be called: %s", type(e).__name__)
        threading.Thread(target=call, name="alarm", daemon=True).start()

    def heartbeat(self) -> None:
        """A breath may take as long as it likes. Between breaths the main loop must get somewhere within STUCK_S; if it
        hangs there (a send, a sync), a beating heart would hide that for good."""
        if not self.busy and not self.clerical and time.monotonic() - self.moved > STUCK_S:
            log.error("the main loop has been stuck for %d min; the heartbeat stops here", STUCK_S // 60)
            return
        try:
            (self.cfg.state_dir / "heartbeat.json").write_text(json.dumps({
                "ts": datetime.now().isoformat(timespec="seconds"), "pid": os.getpid(),
                "last_breath": self.session.state.get("last_label"), "busy": self.busy[1] if self.busy else ""}), encoding="utf-8")
        except OSError:
            pass
        self.sound_alarm_clock()

    def check_requests(self) -> None:
        """Between breaths only: honour rotate/restart flags written by Agent's tools, then apply any
        proposal Operator has approved, so an `ok` never waits for the tick to come round."""
        rp = self.cfg.state_dir / "rotate_requested.json"
        if rp.exists():
            reason = _flag_reason(rp)
            rp.unlink(missing_ok=True)
            self.archive_handoff(datetime.now(), stamp_time=True)
            self.session.rotate(f"requested by Agent: {reason}")
            daylog.append("body", f"session rotated at Agent's request ({reason}); the next breath opens fresh")
        rr = self.cfg.state_dir / "restart_requested.json"
        if rr.exists():
            reason = _flag_reason(rr)
            rr.unlink(missing_ok=True)
            log.info("restart requested by Agent: %s", reason)
            daylog.append("body", f"restarting the body at Agent's request ({reason})")
            self.exit_code = 3
            self.stop.set()
            self.wake.set()
        if not self.stop.is_set():
            self.apply_proposals()

    # ---------------------------------------------------------- what Operator writes
    def _check_inbound_health(self, ch: Channel) -> None:
        """A channel can stop hearing while it still speaks, and Operator would wait for an answer that never comes."""
        if ch.inbound_ok_again:
            ch.inbound_ok_again = False
            self._note_trouble(ch, "")
            log.info("%s can be heard again", ch.label)
            daylog.append("body", f"{ch.label} can be heard again")
            self.channels.send(f"[runtime] {ch.label} is working again.", ch.name)
        description, ch.inbound_fault = ch.inbound_fault, None
        if not description:
            return
        self._note_trouble(ch, description)
        log.error("nothing comes in from %s: %s", ch.label, description)
        daylog.append("body", f"nothing comes in from {ch.label}: {description}")
        now, last = datetime.now(), self.last_inbound_notice.get(ch.name)
        if last and now - last < INBOUND_NOTICE_EVERY:
            return
        self.last_inbound_notice[ch.name] = now
        if done := ch.reclaim(description):
            daylog.append("body", done)
        self.channels.send(f"[runtime] I am not receiving {ch.label} messages — {description} {done or 'Anything you send there is not reaching me.'}", ch.name)

    def _note_trouble(self, ch: Channel, why: str) -> None:
        """For the page, where Operator looks when another channel is silent."""
        with may_fail("noting how a channel is"), State(self.cfg.state_dir) as db:
            db.set(f"trouble {ch.name}", why)

    def listen_loop(self, ch: Channel) -> None:
        """A thread for each channel. Its mark says how far what came is in; None: whatever the channel still holds."""
        mark, troubles, key = None, 0, f"heard {ch.name}"
        self._note_trouble(ch, "")
        with may_fail(f"reading how far {ch.label}'s messages were taken in"), State(self.cfg.state_dir) as db:
            mark = db.get(key) or (db.get("tg_offset") if ch.name == "telegram" else None) or None      # the last: from when there was only Telegram
        while not self.stop.is_set():
            got = []
            try:
                got = ch.listen(mark)
                self.heartbeat()
                self._check_inbound_health(ch)
                while got:
                    after, raw = got[0]
                    self._take_in(ch, raw)
                    with may_fail(f"noting how far {ch.label}'s messages are in"), State(self.cfg.state_dir) as db:
                        db.set(key, after)           # only after the message itself is
                    got.pop(0)
                    mark, troubles = after, 0
                troubles = 0
            except Exception as e:  # noqa: BLE001 — this thread is how Operator reaches Agent; it may not end
                troubles += 1
                log.exception("taking in what came from %s failed (%d)", ch.label, troubles)
                # a disk or a database in use will be free again, and the channel gives the message again until then
                if got and troubles >= TAKE_IN_TRIES and not isinstance(e, (OSError, sqlite3.Error)):
                    (mark, raw), troubles = got[0], 0
                    with may_fail("noting that one was passed over"), State(self.cfg.state_dir) as db:
                        db.set(key, mark)
                    with may_fail("saying that a message was lost"):
                        if ch.from_operator(raw):       # nobody else's words go into the memory
                            daylog.append("body", f"this from {ch.label} could not be taken in: {str(raw)[:2000]}")
                            self.channels.send("[runtime] A message of yours could not be taken in. Please send it again in other words.", ch.name)
                self.stop.wait(min(2 ** troubles, 30))

    def _take_in(self, ch: Channel, raw) -> None:
        """One thing that a channel has heard. Operator's `ok <id>` goes to its proposal, and all else they write into the inbox. This
        may run again for the same message, and what goes wrong with a verdict must not cost them their message."""
        if raw is None:
            return
        h = ch.read(raw)                     # None when it is not from Operator, in the private chat with them
        if h is None or not (text := h.words()).strip():
            return
        with self.taking:
            self._take_in_one(ch, h, text)

    def _take_in_one(self, ch: Channel, h: Heard, text: str) -> None:
        here = (ch.name, h.ref)
        if h.own and (order := orders.read(h.text)):
            if self.settled[0] != here:
                self.settled = (here, [], True)
                self.obey(order, ch, h.proven)
            return
        if h.own and self.settled[0] != here:
            self.settled = (here, [], False)
            with may_fail("settling a proposal"):
                self.settled = (here, *proposals.settle_all(self.cfg.home, h.text, self.cfg.state_dir,
                                                            (ch.name, h.order if h.proven and ch.approves else None)))
        verdicts, bookkeeping = self.settled[1:] if self.settled[0] == here else ([], False)
        new = None
        if not bookkeeping:
            with State(self.cfg.state_dir) as db:
                new = db.enqueue(ch.name, h.ref, h.sender, text, {"order": h.order, "media": h.media, "own": h.text if h.proven else ""})
        with may_fail("noting where Operator wrote last"), State(self.cfg.state_dir) as db:
            db.set("last_channel", ch.name)
        if not (new or verdicts):
            return
        self.wake.set()                      # an approval is applied at the next gap between breaths
        with may_fail("the daily log"):
            daylog.append("Operator", text)
            for pid, outcome in verdicts:
                log.info("proposal %s: %s", pid, outcome)
                daylog.append("body", f"proposal {pid} {outcome}")
        if done := [f"proposal {pid}: {outcome}" for pid, outcome in verdicts if not outcome.startswith(approvals.NOT_YET)]:
            self.channels.send("[runtime] " + "; ".join(done) + ".", ch.name)
        for pid, outcome in verdicts:
            if outcome.startswith(approvals.NOT_YET):
                asked = []
                approvals.tell(self.cfg.state_dir, pid, self.cfg.home / "proposals" / "runtime" / pid,
                               lambda said, answers: asked.append(self.channels.tell(said, ch.name, answers)) or asked[-1],
                               f"[runtime] Proposal {pid} is {outcome}.", f"Say `ok {pid}` again here if you want that.")
                if not asked[0] or asked[0][0] != ch.name:       # a yes doesn't count where it was given: say so there
                    elsewhere = f"I have asked you on {channels.label(asked[0][0])}." if asked[0] else "No channel where a yes counts could be reached."
                    self.channels.send(f"[runtime] Proposal {pid} is {outcome}. {elsewhere}", ch.name)
        if new:
            log.info("inbound from %s on %s (%d chars)", h.sender, ch.label, len(text))
            if (mail := self.mail) is not None:
                mail.arrived.set()
            with may_fail("the line that Agent is busy"):
                self._maybe_busy_notice(new)

    def obey(self, order: str, ch: Channel, proven: bool) -> None:
        """One of Operator's words to the body (body/orders.py). Whoever can't prove that they are Operator can hold things up, and not set them going."""
        now = datetime.now()
        daylog.append("Operator", f"/{order}")
        with State(self.cfg.state_dir) as db:
            db.set("last_channel", ch.name)
            if order in ("stop", "pause"):
                orders.pause(db, now)
            said = ("" if order != "go" else orders.go(db, now) if proven else
                    f"{ch.label} can't prove that this is you, so what is held stays held. Say it on another channel, or to scripts/talk.py.")
        if order == "status":
            said = orders.status(self.cfg.state_dir, self.cfg.home, f"{'task' if self.busy[0] == 'drive' else 'message'} {self.busy[1]}" if self.busy else "a script or a background job" if self.clerical else "",
                                 f"{self._model_pref() or self.cfg.self_model or 'its own choice'} on {self.session.engine.cli}", self.coming(now), now)
        if order == "stop":
            threading.Thread(target=self.halt, args=(ch.name,), name="stop", daemon=True).start()
            return
        if order.startswith("show"):
            threading.Thread(target=self.show_proposal, args=(order[5:], ch), name="show", daemon=True).start()
            return
        if order == "pause":
            said = f"Paused. {'The agent finishes ' + self.busy[1] + ' first. ' if self.busy else ''}Nothing starts by itself until /go; messages are answered. /stop ends what runs."
        daylog.append("body", said.splitlines()[0])
        self.channels.send(f"[runtime] {said}", ch.name)
        self.wake.set()

    def show_proposal(self, pid: str, ch: Channel) -> None:
        """All of a proposal into the chat it was asked for in, as a file where files can go. A yes after it counts for exactly this."""
        with may_fail("showing a proposal"):
            waiting = proposals.summary(self.cfg.home)["open"]
            page = proposals.find(self.cfg.home, pid or waiting[0]) if pid or len(waiting) == 1 else None
            if page is None:
                self.channels.send(f"[runtime] {f'There is no proposal {pid}.' if pid else 'Say which.' if waiting else 'No proposal waits for you.'}"
                                   + (f" Waiting: {', '.join(waiting)}" if waiting else ""), ch.name)
                return
            folder = page.parent / page.stem
            mark, text = approvals.digest(folder), approvals.whole(page)
            with tempfile.TemporaryDirectory(prefix="agent-show-") as d:
                (at := Path(d) / f"{page.stem}.txt").write_text(text, encoding="utf-8")
                there = ch.send_file(at, f"Proposal {page.stem}, whole")[0]
            if not there and not self.channels.send(text, ch.name)[0]:
                return
            if mark and folder.parent.name == "runtime" and not approvals.tell(self.cfg.state_dir, page.stem, folder, lambda said, answers: self.channels.tell(said, ch.name, answers),
                                                                    f"[runtime] That is all of proposal {page.stem}.", only=mark):
                self.channels.send(f"[runtime] The files of {page.stem} were changed while you were sent them, or a yes doesn't count here. Say /show {page.stem} again.", ch.name)

    def halt(self, to: str) -> None:
        """End the program that runs now and all it has started, and what Operator had written before with it. In a thread of its own: it may
        take some seconds, and the channel must go on hearing."""
        busy, clerk, done, beside = self.busy, self.clerical, "Nothing was running.", []
        with may_fail("ending the side jobs"):           # before the breath, which may wait for one of them
            beside += side.stop(self.cfg.home, self.cfg.state_dir)
        if busy or clerk:
            with State(self.cfg.state_dir) as db:
                self.halted_to = max((r["id"] for r in db.unanswered()), default=0)
            self.halted = busy
            until = time.monotonic() + 60
            while time.monotonic() < until and (self.busy is busy if busy else self.clerical):
                if pid := procs.recorded():           # not there yet while it starts, or between two tries
                    log.warning("Operator said /stop: ending %s (pid %s)", busy or "a background job", pid)
                    procs.end_tree(pid)
                time.sleep(0.5)
            over = self.busy is not busy if busy else not self.clerical
            done = (f"Stopped: {busy[1] if busy else 'a background job, which runs again later'}." if over else
                    f"{busy[1] if busy else 'A script'} could not be stopped; it is still running.")
        with may_fail("ending the side jobs"):           # and one that it has given out since
            beside += side.stop(self.cfg.home, self.cfg.state_dir)
        if beside:
            done = f"{'' if done == 'Nothing was running.' else done + ' '}{len(beside)} side job{'s' if len(beside) != 1 else ''} ended ({', '.join(beside)})."
        with may_fail("noting the stop"):
            daylog.append("body", f"{done} Nothing starts by itself until /go.")
        self.channels.send(f"[runtime] {done} Nothing starts by itself until /go. What you write from now on is answered"
                           + ("; what you wrote before is not." if busy else "."), to)
        self.wake.set()

    def on_halted(self, what: str) -> None:
        """The breath is gone at Operator's word. What they had written before the word goes with it: they write again what still matters."""
        ids = [m["id"] for m in self._pending() if m["id"] <= self.halted_to]
        self.close(ids, "stopped by Operator")
        self.read_unanswered -= set(ids)
        self.stopped_note = (f"Operator stopped your last breath ({what}) with /stop. Some of its work may be done and some not: look before you go on with "
                             f"it, and go on only if they say so.")

    def holds(self) -> str:
        """Why nothing may start by itself, if so; and the one line to Operator when it is the day's limit."""
        now = datetime.now()
        with State(self.cfg.state_dir) as db:
            why = orders.held(db, now)
            told = why and not db.get("paused") and self.limit_told != (day := now.date().isoformat()) and db.get("limit_told") != day
            if told:
                db.set("limit_told", day)
                self.limit_told = day
        if told:
            daylog.append("body", f"nothing starts by itself: {why}")
            self.outbox.add(f"[runtime] Nothing starts by itself any more today: {why}. You are still answered. /go lifts the limit until midnight; "
                            f"AGENT_DAY_TOKENS in .env sets it.", now, notice=True)
        return why

    def coming(self, now: datetime, most: int = 3) -> list[str]:
        """The next things that start by themselves today or were asked for."""
        rows = [(f"{now.date()}T{d.at}", d.name) for d in self.scheduler.drives
                if now.weekday() in d.days and (not d.dom or d.dom == now.day) and d.at > f"{now:%H:%M}"]
        rows += [(str(w.get("at", "")), f"wake-up: {' '.join(str(w.get('note', '')).split())[:60]}") for w in self.scheduler.all_wakes()]
        return [f"{at[11:16] if at[:10] == str(now.date()) else at[5:16].replace('T', ' ')} {what}" for at, what in sorted(rows)[:most]]

    def _maybe_busy_notice(self, number: int | None = None) -> None:
        """One short line to Operator when his message lands mid-drive. Never while a reply to him is in progress.
        When the running breath can be handed the message, only if it is still unread a minute later: Agent reads
        between steps, and a single step can be long."""
        busy = self.busy
        if not busy or busy[0] != "drive" or self.busy_notified:
            return
        if self.mail is not None and number is not None:
            t = threading.Timer(UNREAD_NOTICE_S, self._unread_notice, args=(self.mail, number, busy[1]))
            t.daemon = True
            t.start()
            return
        self.busy_notified = True
        self.channels.send(f"[runtime] Agent is in the middle of a scheduled task ({busy[1]}) and will answer as soon as it finishes.")

    def _unread_notice(self, mail: Mail, number: int, label: str) -> None:
        if self.mail is mail and not self.busy_notified and mail.unread(number):
            self.busy_notified = True
            self.channels.send(f"[runtime] Agent is in one long step of a scheduled task ({label}) and will see your message when it ends.")

    # ---------------------------------------------------------- breaths
    def _pending(self) -> list[dict]:
        with State(self.cfg.state_dir) as db:
            return [dict(r) for r in db.unanswered() if r["id"] not in self.closed]

    def answer_inbox(self) -> None:
        """Everything Operator has sent since the last reply goes into ONE breath, wherever they wrote it: a message that an app
        split, or several sent while a drive ran, arrive together and get one answer, which goes to where the last of them came from."""
        self.note_postbox()
        if self.closed:
            self.close([])
        if self.msg_hold_until and datetime.now() < self.msg_hold_until or self.unreachable():
            return
        pending = self._ready()
        if not pending:
            return
        # let a multi-part send finish landing before we read it
        for _ in range(INBOX_SETTLE_S * 2):
            newest = max(datetime.fromisoformat(m["received"]) for m in pending)
            if (datetime.now() - newest).total_seconds() >= INBOX_SETTLE_S:
                break
            time.sleep(0.5)
            pending = self._ready() or pending
        self.hand_over_first()
        now = datetime.now()
        prompt, label = compose_inbox_prompt(pending, now)
        ids = [m["id"] for m in pending]
        prompt += self.session.bearing("\n".join(m["text"] for m in pending))
        if self.read_unanswered & set(ids):
            prompt += "\n\n(You read this during your last breath, and nothing you sent since answered it.)"
        keys = [f"message {i}" for i in ids]
        if note := self.owed.note(keys):
            prompt += f"\n\n{note}"
        self.owed.start(keys, now)
        try:
            with self.typing(self._channel_of(ids)):
                res = self._breathe(prompt, kind="conversation", label=label, in_hand=ids)
        except Halted:
            self.on_halted(f"to answer {label}")
            return
        except Exception as e:  # noqa: BLE001 — a CLI that is missing for a moment, say, while it updates
            whose = self.whose_fault(keys, e)
            if whose == "own":
                log.error("the run for %s failed: %r", label, e, exc_info=not isinstance(e, BreathError))
                self.on_failed_reply(pending, str(e) or repr(e), getattr(e, "began", False))
            elif whose == "unknown":
                self.set_apart(keys, alone=True)
            elif isinstance(e, CapError):
                self.msg_hold_until = datetime.now() + timedelta(minutes=5)
                self.on_cap(e)
            else:
                self.on_outage(e, for_operator=True)
            return   # left unanswered; answered when the mind is back
        done = [*ids, *res.also_answered]
        self.record(res, "conversation", label, sync_after=False)   # the reply goes first; the sync can take a while
        self.last_exchange_at = datetime.now()
        if res.text.strip():
            self.outbox.add(res.text, datetime.now(), to=self._channel_of(done))       # kept before its message is closed, sent after
        else:
            log.warning("empty reply to %s", label)
        self.close(done)
        self.read_unanswered -= set(done)
        self.flush_unsent(at_once=True)
        with may_fail("the sync"):
            self.note_sync(sync.sync_self(self.cfg.home, f"conversation {label}"))
        self.check_requests()
        if not self.stop.is_set() and self._ready():
            self.answer_inbox()   # something arrived while we were answering

    def _channel_of(self, ids: list[int]) -> str:
        with may_fail("looking up where a message came from"), State(self.cfg.state_dir) as db:
            return db.channel_of(ids)
        return ""

    @contextmanager
    def typing(self, channel: str):
        """While an answer is being written, the channel shows it, if it can."""
        done, ch = threading.Event(), self.channels.named(channel)

        def show() -> None:
            while not done.wait(TYPING_S):
                try:
                    ch.typing()
                except Exception as e:  # noqa: BLE001
                    log.debug("typing was not shown: %s", e)
        if ch:
            threading.Thread(target=show, name="typing", daemon=True).start()
        try:
            yield
        finally:
            done.set()

    def _ready(self) -> list[dict]:
        """The messages for the next breath: all that may be answered now, together. One that keeps failing gets a
        breath of its own, after the others, so that what is wrong with it is not laid at their door."""
        now = datetime.now()
        rows = [m for m in self._pending() if not self.owed.waits(f"message {m['id']}", now)]
        return [m for m in rows if not self.owed.get(f"message {m['id']}").get("alone")] or rows[:1]

    def close(self, ids: list[int], error: str | None = None) -> None:
        """These messages are done with. If the inbox can't be written now, it is at the next pass; until then they
        are remembered here, so that none is answered twice."""
        self.closed.update({i: error for i in ids})
        self.owed.over([f"message {i}" for i in ids])
        with may_fail("closing the messages in the inbox"), State(self.cfg.state_dir) as db:
            for uid, why in list(self.closed.items()):
                db.answered(uid, error=why)
                del self.closed[uid]

    def whose_fault(self, keys: list[str], e: Exception) -> str:
        """A breath for `keys` has failed. "mind": it is away (a cap, an outage), so it is owed another and all else
        waits too. "own": it fails on its own account, which is counted and has an end. "unknown": it can't be told.
        The CLI's words for a cap or an outage can also come from this one breath, every time it is run (its text,
        say, or its length while the service is failing in part), and it would then hold up everything after it for
        good. So from the third time in a row two things are looked at. Has another breath got through since the last
        time? Then it is this one. If not, does either mind answer a bare question? Then the others go ahead while this
        one waits by itself, and nothing is counted: a short question may pass where no long breath does."""
        now, began = datetime.now(), getattr(e, "began", False)
        if not isinstance(e, (CapError, OutageError)):
            return "own"
        before = {k: self.owed.get(k) for k in keys}
        last, met = max(r.get("at", "") for r in before.values()), 1 + max(r.get("met", 0) for r in before.values())
        for k in keys:
            self.owed.broke(k, now, str(e) or repr(e), began, met=before[k].get("met", 0) + 1)
        if met < ASK_FROM:
            return "mind"
        if last and self.last_good > last:
            log.warning("%s has failed %d times while other runs got through: the fault is its own", keys, met)
            return "own"
        minds = dict.fromkeys([self._model_pref() or self.cfg.self_model, self.cfg.fallback_model])
        return "unknown" if any(answers(self.cfg, m) for m in minds if m) else "mind"

    def set_apart(self, keys: list[str], **more) -> None:
        """These wait by themselves for a while and the rest go ahead; the first breath that gets through ends it."""
        now = datetime.now()
        for k in keys:
            r = self.owed.get(k)
            n = min(max(r.get("met", 0) - ASK_FROM, 0), len(APART) - 1)
            self.owed.broke(k, now, r.get("why", ""), False, until=stamp(now + timedelta(minutes=APART[n])), apart=True, **more)
            log.warning("%s has failed %d times and a model answers; it waits by itself for %d min", k, r.get("met", 0), APART[n])

    def run_drive(self, d: Drive) -> None:
        now = datetime.now()
        log.info("drive %s (%s)", d.name, d.kind)
        try:
            if d.kind == "script" and d.script or d.kind == "housekeeping" and d.task:
                self.clerical = True
                try:
                    detail = (housekeeping.run_script(self.cfg, d.script) if d.kind == "script" else
                              housekeeping.TASKS[d.task](self.cfg))
                finally:
                    self.clerical, self.moved = False, time.monotonic()
                self.scheduler.mark(d, now, "ok", detail)
                return
            found = ""
            if d.gate:
                self.clerical = True
                try:
                    go, found = housekeeping.check(self.cfg, d.gate, self.session.engine.env())
                finally:
                    self.clerical, self.moved = False, time.monotonic()
                if not go:
                    log.info("%s: its check finds nothing to do", d.name)
                    self.scheduler.mark(d, now, "ok", "its check found nothing to do")
                    return
            if d.name == "handoff":
                self.archive_handoff(now)
            self.note_postbox()
            prompt = f"{header(now, 'drive: ' + d.name)}\n\n{d.prompt.strip()}" + (f"\n\n{found}" if found else "")
            if d.rotate_after:
                prompt = boot.last_words(prompt)
            daylog.append(f"drive {d.name}", d.prompt.strip()[:400])
            self.owed.start([d.key], now)
            res = self._breathe(prompt, kind="drive", label=d.name, effort=d.effort)
        except Halted:
            self.on_halted(f"drive {d.name}")
            self.owed.over([d.key])
            self.scheduler.mark(d, now, "stopped", "by Operator")
            return
        except Exception as e:  # noqa: BLE001
            began_at, now, why = now, datetime.now(), str(e) or repr(e)
            if d.kind != "self" and isinstance(e, CapError):
                # the clerical mind is capped. It has no spare, and Agent's own breaths may still get through: hold this alone
                log.warning("task %s met a usage cap; it is tried again inside its window", d.name)
                self.owed.broke(d.key, now, why, False, until=stamp(now + timedelta(minutes=self.cfg.cap_snooze_min)))
                return
            whose = self.whose_fault([d.key], e)
            if whose == "own":
                log.error("task %s failed: %s", d.name, why, exc_info=not isinstance(e, BreathError))
                self.on_failed_drive(d, began_at, why, getattr(e, "began", False))
                return
            # not marked: a drive stays due inside its window, and a wake goes back on the list, before anything else
            self.scheduler.restore([d], "its breath met " + ("a usage cap" if isinstance(e, CapError) else "an outage"))
            if whose == "unknown":
                self.set_apart([d.key])
            else:
                self.on_cap(e) if isinstance(e, CapError) else self.on_outage(e)
            return
        self.scheduler.mark(d, now, "ok", f"{res.turns} turns")   # the breath has run: nothing below may have it run again
        self.record(res, "drive", d.name)
        if d.rotate_after:
            self.session.rotate(f"handoff ({d.name})")
        self.check_requests()

    def on_failed_drive(self, d: Drive, now: datetime, why: str, began: bool) -> None:
        """A failure of the breath's own. It is tried twice more, a day's drive inside its window, then given up in the
        daily log, where Agent will read it. A loop has its next turn already."""
        if self.scheduler.put_off(d, datetime.now(), why, began):
            return
        if d.wake or d.day:
            self.say_given_up(d.name, why, d.wake)
            if d.kind != "self":            # the agent had no part in it, and a backup that is not made should not wait to be missed
                self.outbox.add(f"[runtime] {d.name} failed every time and was given up: {why[:300]}", datetime.now(), notice=True)
        else:
            tries = self.owed.get(d.key).get("tries", 0) + 1
            self.owed.broke(d.key, datetime.now(), why, began, tries=tries)
            if tries == len(RETRY_AFTER) + 1:
                with may_fail("the daily log"):
                    daylog.append("body", f"{d.name} has failed {tries} turns in a row ({why[:160]}). It goes on until cancel_wake.")
        self.scheduler.mark(d, now, "error", why[:200])

    @staticmethod
    def say_given_up(name: str, why: str, wake: dict | None) -> None:
        note = f" Its note: {wake.get('note', '')}" if wake else ""          # whole: the wake is gone, and this is where it can still be read
        with may_fail("the daily log"):
            daylog.append("body", f"{name} failed every time and was given up ({why[:160]}).{note}")

    def catch_up(self) -> None:
        """No breath is running. What this body keeps and could not read or write before is read and written now."""
        kept = (self.owed.file, self.scheduler.hand, self.outbox.file)
        for k in kept:
            k.settle()
        if any(k.late for k in kept):
            for k in kept:
                k.late = False
            self.recover()

    def greet(self) -> None:
        """On its first day the agent speaks first. Whoever has just set it up looks at an empty page, and doesn't know yet what to write."""
        state = self.cfg.state_dir
        if not self.channels or not parts.on("first_talk") or self.session.state.get("id") or not boot.new_here(self.cfg.home, state, datetime.now()):
            return
        with State(state) as db:
            if db.get("greeted") or any(db.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("breaths", "inbox")):
                return
            db.set("greeted", datetime.now().isoformat(timespec="seconds"))
        with store.changing(state / "wakeups.json", []) as items:
            items.append({"id": "first", "at": datetime.now().isoformat(timespec="minutes"), "first": True, "note": "its first day: it says hello"})

    def recover(self) -> None:
        """At the body's start: what the last one was in the middle of when it ended without a word (a power cut, a
        kill). That counts as a try, so a breath that takes the body down with it has an end too."""
        wakes = {f"wake {w.get('id')}": w for w in self.scheduler.all_wakes()}
        once = [f"wake {w.get('id')}" for w in self.scheduler.hand.data]
        given_up, turns = [], {}
        for key in self.owed.interrupted():
            r = self.owed.get(key)
            r = self.owed.broke(key, datetime.fromisoformat(r["started"]), "the body stopped before it had ended", True,
                                tries=r.get("tries", 0) + 1, kills=r.get("kills", 0) + 1)
            loop = key.startswith("wake ") and key not in once         # it may fail as often as it likes, but not do this
            if r["kills" if loop else "tries"] > len(RETRY_AFTER):
                given_up.append(key)
            elif key.startswith("wake "):
                turns[key.removeprefix("wake ")] = r["at"][11:16]
        self.scheduler.recover(turns, given_up)
        for key in given_up:
            why = f"the body stopped {self.owed.get(key)['tries']} times while it ran"
            log.error("%s is given up: %s", key, why)
            what, _, rest = key.partition(" ")
            if what == "message":
                with State(self.cfg.state_dir) as db:
                    rows = [dict(m) for m in db.unanswered() if str(m["id"]) == rest]
                self.give_up_messages(rows, why)
                continue
            if what == "drive":
                name, _, day = rest.rpartition(" ")
                self.scheduler._mark(name, day, "error", why)
            self.owed.over([key])
            self.say_given_up(key, why, wakes.get(key))

    def archive_handoff(self, now: datetime, stamp_time: bool = False) -> None:
        hp = self.cfg.home / "memory" / "handoff.md"
        if hp.exists():
            stamp = now.strftime("%Y-%m-%d-%H%M") if stamp_time else now.strftime("%Y-%m-%d")
            dest = self.cfg.home / "memory" / "archive" / f"handoff-{stamp}.md"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(hp, dest)

    LATE_HANDOFF = ("It is now {now}, and yesterday's session is still open because the nightly handoff did "
                    "not run. Before this session closes, overwrite memory/handoff.md for the you that wakes "
                    "next: where things stand, what is owed, what you were in the middle of, anything Operator "
                    "said that matters. Under 3,000 characters. Then stop; the body rotates the session after this.")
    FULL_HANDOFF = ("It is {now}, and this session is closed after this breath: {why}. Before it closes, overwrite "
                    "memory/handoff.md for the you that carries on in a new one, today: where things stand, what you were in "
                    "the middle of and the next step, what is owed, anything Operator said that matters. Under 3,000 "
                    "characters. Then stop. The next breath opens with it and with what the daily log holds since.")

    def record(self, res, kind: str, label: str, sync_after: bool = True) -> None:
        """Log the breath and its words, then commit the home. A reply passes sync_after=False and
        syncs after sending, so a slow sync cannot hold the reply back. The breath has run, so nothing here may
        raise: its caller would take that for a breath that failed."""
        u = res.usage or {}
        with may_fail("recording the breath"), State(self.cfg.state_dir) as db:
            db.record_breath(started=None, ended=datetime.now().isoformat(timespec="seconds"), kind=kind, label=label,
                             model=res.model, session=res.session_id, ok=int(res.ok),
                             input_tokens=u.get("input_tokens"), cache_read=u.get("cache_read_input_tokens"),
                             cache_create=u.get("cache_creation_input_tokens"), output_tokens=u.get("output_tokens"),
                             cost_usd=res.cost_usd, turns=res.turns, note=None)
            if res.signin_ends:
                db.set("signin_ends", res.signin_ends)
        self.postbox_shown()
        other = [m for m in res.models if res.asked and not m.startswith(res.asked)]
        with may_fail("writing the breath to the daily log"):
            if other:      # a safeguard or an outage can switch the mind partway
                daylog.append("body", f"{kind} {label} was asked of {res.asked}; {', '.join(other)} wrote "
                                      f"{'part' if len(other) < len(res.models) else 'all'} of it")
            if res.text.strip():
                daylog.append("Agent", res.text)
        with may_fail("the look at the rules"):
            standing.watch(self.cfg.home, self.cfg.state_dir)
        if sync_after:
            with may_fail("the sync"):
                self.note_sync(sync.sync_self(self.cfg.home, f"{kind} {label}"))

    postbox_state = None       # {"seen": [...], "waiting": [...]}; read from state/postbox.json at the first look

    def note_postbox(self) -> None:
        """Files another agent leaves in the post box. A name
        not seen before goes to the daily log once and into the header of the next breath, and stays in the header
        until a breath has been recorded. It starts no breath, so two bodies doing this cannot answer each other in
        a loop. The first look only learns what is already there. Nothing here may stop a tick."""
        global postbox_note
        try:
            try:
                names = sorted(p.name for p in self.cfg.postbox.iterdir()
                               if not p.name.startswith((".", "~")) and not p.name.endswith((".tmp", ".part")))
            except OSError:
                return                                 # no such folder, or unreadable now: nothing to say
            sp = self.cfg.state_dir / "postbox.json"
            st = self.postbox_state
            if st is None and sp.exists():
                try:
                    st = json.loads(sp.read_text(encoding="utf-8"))
                    st = {"seen": [str(n) for n in st["seen"]], "waiting": [str(n) for n in st["waiting"]]}
                except (OSError, ValueError, KeyError, TypeError) as e:
                    log.warning("post box state unreadable (%s); learning the folder again", e)
                    st = None
            first = st is None
            if first:
                st = {"seen": [], "waiting": []}
            known = set(st["seen"])
            new = [n for n in names if n not in known]
            if new and not first:                      # logged before it counts as seen: a failed line is retried
                daylog.append("body", f"new in the post box {self.cfg.postbox}: " + ", ".join(new)[:400])
            st = {"seen": st["seen"] + new, "waiting": st["waiting"] + ([] if first else new)}
            self.postbox_state = st                    # kept in memory too: a failed write must not repeat the line
            if new or first:
                self._save_postbox(sp, st)
            postbox_note = postbox_text(st["waiting"])
        except Exception:  # noqa: BLE001
            log.exception("post box look failed; continuing")

    def postbox_shown(self) -> None:
        """A breath has been recorded, and its header carried the note: those files are no longer new."""
        global postbox_note
        st = self.postbox_state
        if st and st["waiting"]:
            self.postbox_state = {"seen": st["seen"], "waiting": []}
            self._save_postbox(self.cfg.state_dir / "postbox.json", self.postbox_state)
        postbox_note = ""

    @staticmethod
    def _save_postbox(sp: Path, st: dict) -> None:
        try:
            sp.write_text(json.dumps(st, indent=1), encoding="utf-8")
        except OSError as e:
            log.error("post box state not saved: %s", e)

    size_skip_noted = ""       # the size skip last written to the daily log, so the same one is written once

    def note_sync(self, result: str) -> None:
        """A sync that keeps failing must not stay hidden in body.log. From the second
        failure in a row every header says so, and the daily log records the streak and its end.
        A size skip goes to the daily log once per change, so Agent sees which file is not backed up."""
        global sync_note
        skipped = result.partition(sync.OVERSIZED)[2]
        if skipped and skipped != self.size_skip_noted:
            daylog.append("body", f"self sync left out of the commit, over {sync.MAX_FILE_BYTES // 2 ** 20} MB: "
                                  f"{skipped[:300]}. Still on disk and not backed up; move it or add an ignore rule.")
        self.size_skip_noted = skipped
        if sync.WAITS in result:
            return                  # not tried this time: neither a success nor one more failure
        if not any(k in result for k in SYNC_FAILED):
            if self.sync_failures >= 2:
                daylog.append("body", f"self sync recovered after {self.sync_failures} failures in a row: {result}")
            self.sync_failures, sync_note = 0, ""
            return
        self.sync_failures += 1
        if self.sync_failures >= 2:
            sync_note = f"SELF SYNC FAILING ({self.sync_failures} in a row; nothing committed or pushed): {result[:160]}"
        if self.sync_failures == 2 or self.sync_failures % 12 == 0:
            daylog.append("body", f"self sync has failed {self.sync_failures} times in a row: {result[:200]}")

    def flush_unsent(self, at_once: bool = False) -> None:
        """The replies on their way to Operator: the new one, and any that could not be sent before."""
        for how, it in self.outbox.flush(self.channels, datetime.now(), at_once) if self.channels else ():
            if how == "kept":
                log.error("send failed: %s; the reply is kept and sent again after %s", it["why"], it["next"][11:16])
            elif how == "sent":
                if it["tries"] > 1:
                    log.info("the reply written %s has reached Operator after %d tries", it["written"], it["tries"])
                if self.cfg.voice_every_message and not it.get("notice"):    # it is written down as sent: this takes a while
                    log.info("the voice of it:%s", self.channels.speak(it["text"], it.get("to", "")) or " nothing to say")
            elif it.get("notice"):
                log.error("the runtime's own notice was refused (%s): %s", it["why"], it["text"][:200])
            else:
                self.outbox.add(f"[runtime] The reply Agent wrote at {it['written'][11:16]} can't be sent ({it['why'][:120]}). "
                                "Agent's daily log has it.", datetime.now(), notice=True)
                with may_fail("the daily log"):
                    daylog.append("body", f"the reply written {it['written'][11:16]} was refused ({it['why']}); it stands in this log")

    def on_failed_reply(self, rows: list[dict], why: str, began: bool) -> None:
        """The breath answering Operator broke off for a reason of its own. A message is tried again, twice, the last
        time by itself; then it is closed and he is told, so one message cannot hold up everything after it. Each has
        its own three: one that came while an older one was failing is not closed with it."""
        now, spent = datetime.now(), []
        for m in rows:
            key = f"message {m['id']}"
            tries = self.owed.get(key).get("tries", 0) + 1
            if tries > len(REPLY_AGAIN_AFTER):
                spent.append(m)
                continue
            more = {"alone": True} if tries == len(REPLY_AGAIN_AFTER) else {}
            self.owed.broke(key, now, why, began, tries=tries, **more,
                            until=stamp(now + timedelta(minutes=REPLY_AGAIN_AFTER[tries - 1])))
        if spent:
            self.give_up_messages(spent, why)

    def give_up_messages(self, rows: list[dict], why: str) -> None:
        self.close([m["id"] for m in rows], error=why[:300])
        with may_fail("the daily log"):
            daylog.append("body", f"the reply to Operator failed {len(REPLY_AGAIN_AFTER) + 1} times and was given up: {why[:200]}")
        for m in rows:
            words = " ".join(m["text"].split())
            self.outbox.add(f"[runtime] Agent's reply to \"{words[:60]}{'…' if len(words) > 60 else ''}\" failed "
                            f"{len(REPLY_AGAIN_AFTER) + 1} times ({why[:200]}). Your message is in the log; write again and "
                            "Agent will see both.", datetime.now(), notice=True, to=m.get("channel") or "")
        with may_fail("telling Operator"):
            self.flush_unsent(at_once=True)

    def unreachable(self) -> bool:
        return self.outage is not None and not self.outage.over(datetime.now())

    def on_outage(self, e: OutageError, for_operator: bool = False) -> None:
        """The mind can't be reached: hold what needs a mind, say so once, and look again (body/outage.py says when)."""
        first = self.outage is None
        self.outage = Outage(e.kind, datetime.now(), self.outage)
        log.warning("%s can't be reached (%s, try %d): %s", self.session.engine.mind, e.kind, self.outage.tries, str(e)[:200].replace("\n", " "))
        if first:
            daylog.append("body", f"{plain(e.kind)}; messages, drives and wake-ups wait until it is back")
        if self.channels and e.kind not in self._outage_told() and (for_operator or e.kind == "signin"):
            if self.channels.send("[runtime] " + tell(e.kind))[0]:
                self._outage_told(self._outage_told() | {e.kind})

    def _outage_told(self, now: set[str] | None = None) -> set[str]:
        """The kinds of this outage Operator has had a line about: one each, however they alternate, and over a restart."""
        if now is None and self.outage_told is None:
            with State(self.cfg.state_dir) as db:
                self.outage_told = set((db.get("outage_told") or "").split())
        elif now is not None and now != self.outage_told:
            self.outage_told = now
            with may_fail("keeping what he was told"), State(self.cfg.state_dir) as db:
                db.set("outage_told", " ".join(sorted(now)))
        return self.outage_told

    def watch_signin(self, now: datetime) -> None:
        """A sign-in ends some weeks after the login, and only Operator can renew it. Unannounced, that costs a day."""
        if in_quiet_hours(self.cfg, now):
            return
        with State(self.cfg.state_dir) as db:
            stamp, told = db.get("signin_ends"), db.get("signin_told")
        notice = signin_notice(stamp, now)
        if not notice or f"{stamp} {notice[0]}" in (told, self.signin_told):
            return
        text = (f"{notice[1]}. Before that, at the computer, run: {self.session.engine.SIGN_IN}. If it runs out first, nothing is lost, "
                "but Agent sleeps until you do.")
        if self.channels and not self.channels.send("[runtime] " + text)[0]:
            return                                  # said again at the next pass
        self.signin_told = f"{stamp} {notice[0]}"
        daylog.append("body", text)
        with State(self.cfg.state_dir) as db:
            db.set("signin_told", f"{stamp} {notice[0]}")

    def outage_over(self) -> None:
        if self._outage_told():
            self._outage_told(set())
        was, self.outage = self.outage, None
        if was:
            daylog.append("body", f"{self.session.engine.mind} can be reached again ({plain(was.kind)} from {was.since:%m-%d %H:%M})")

    def on_cap(self, e: CapError) -> None:
        until = datetime.now() + timedelta(minutes=self.cfg.cap_snooze_min)
        log.warning("usage cap on both models: %s (hint: %s)", str(e)[:200].replace("\n", " "), e.reset_hint)
        self.scheduler.snooze(until)
        if self.last_cap_notice is None or datetime.now() - self.last_cap_notice > CAP_NOTICE_EVERY:
            hint = f" — {e.reset_hint}" if e.reset_hint else ""
            # Once per CAP_NOTICE_EVERY: a line in the daily log, so the day's record says why it is
            # empty, and the same line to Operator, with the send's outcome logged either way.
            daylog.append("body", f"usage cap on both minds{hint}; Agent is asleep until it lifts and drives are snoozed")
            if self.channels:
                ok, detail = self.channels.send(f"[runtime] Agent's usage cap is reached{hint}. "
                                          f"Your messages are kept and will be answered when it lifts.")
                log.info("cap notice to Operator: %s (%s)", "sent" if ok else "NOT sent", detail)
            self.last_cap_notice = datetime.now()

    # ---------------------------------------------------------- rotation
    def maybe_rotate_for_new_day(self, now: datetime) -> None:
        s = self.session.state
        if s.get("id") and s.get("day") and s["day"] != now.date().isoformat() and now.hour >= NEW_DAY_HOUR:
            self.hand_off_and_close(now, "handoff (late)", self.LATE_HANDOFF, "yesterday's session is still open",
                                    "new day (the nightly handoff did not close the previous session)")

    def maybe_rotate_when_full(self, now: datetime) -> None:
        if self.session.id and (why := self.session.full()):
            self.hand_off_and_close(now, "handoff (full)", self.FULL_HANDOFF, why, why)

    def hand_off_and_close(self, now: datetime, label: str, words: str, why: str, reason: str) -> None:
        """Close the session, and give the Agent in it the chance to write the handoff first."""
        if self.owed.waits("late handoff", now):
            return
        if self.session.state.get("breaths", 0) > 0:
            try:
                self.archive_handoff(now, stamp_time=label != "handoff (late)")
                prompt = boot.last_words(f"{header(now, f'drive: {label}')}\n\n{words.format(now=now.strftime('%A %H:%M'), why=why)}")
                daylog.append(f"drive {label}", f"{why}; writing the handoff before it closes")
                res = self._breathe(prompt, kind="drive", label=label, effort="medium")
                self.record(res, "drive", label)
            except Halted:
                self.on_halted(label)          # the session stays open: its handoff is written after /go
                return
            except Exception as e:  # noqa: BLE001
                whose = self.whose_fault(["late handoff"], e)
                if whose != "own":       # the session waits for the mind rather than close without a word
                    if whose == "unknown":
                        self.set_apart(["late handoff"])
                    else:
                        self.on_cap(e) if isinstance(e, CapError) else self.on_outage(e)
                    return
                log.error("the %s failed; closing the session without it: %r", label, e)
            self.owed.over(["late handoff"])
        self.session.rotate(reason)

    # ---------------------------------------------------------- main
    def conversation_grace(self) -> None:
        """After an exchange with Operator, wait a little for a follow-up before starting a drive,
        answering anything that arrives. The drive then runs to completion; later messages queue. It is never longer than
        that, whatever the clock says: one that was set back, as on an autumn night, puts the last message into the future."""
        seen, since = None, 0.0
        while not self.stop.is_set():
            self.moved = time.monotonic()
            last = self.last_exchange_at
            ob = self.cfg.state_dir / "last_outbound.json"   # a message Agent sent on their own initiative
            if ob.exists():
                try:
                    t = datetime.fromisoformat(json.loads(ob.read_text(encoding="utf-8"))["at"])
                    last = max(last, t) if last else t
                except (OSError, ValueError, KeyError):
                    pass
            if not last:
                return
            if last != seen:
                seen, since = last, time.monotonic()
            remaining = self.cfg.conversation_grace_s - max((datetime.now() - last).total_seconds(), time.monotonic() - since)
            if remaining <= 0:
                return
            self.rest(min(remaining, 30))
            self.wake.clear()
            self.answer_inbox()   # refreshes last_exchange_at if something was answered
            self.apply_proposals()   # an `ok <id>` that landed during the wait is applied now, not after the drive

    def apply_proposals(self) -> None:
        """Approved proposals that carry replacement files get applied, tested, committed; restart if code changed."""
        try:
            from body import apply
            results = apply.apply_approved(self.cfg, notify=self.channels.send, tell=lambda said, answers: self.channels.tell(said, answers=answers))
        except Exception:  # noqa: BLE001
            log.exception("applying proposals crashed")
            return
        for pid, ok, detail, needs_restart in results:
            daylog.append("body", f"proposal {pid} {'applied' if ok else 'FAILED to apply'}: {detail}")
            if needs_restart:
                log.info("proposal %s changed the body's files; restarting", pid)
                self.exit_code = 3
                self.stop.set()
                self.wake.set()

    def asleep(self) -> bool:
        """A usage cap or an outage: nothing that needs a mind can run."""
        return self.scheduler.snoozed(datetime.now()) or self.unreachable()

    def tick(self, now: datetime) -> int:
        """One pass: rotate if a new day, answer the inbox, run due drives with conversation between them."""
        self.moved = time.monotonic()
        self.heartbeat()
        with may_fail("catching up with what could not be read or written"):
            self.catch_up()
        with may_fail("the look at the side jobs"):
            side.settle(self.cfg.home, self.cfg.state_dir)
        held = self.holds()
        self.hand_over_first()                                   # before yesterday's session is closed: its handoff is for the one who was in it
        if not self.asleep() and not held:
            self.maybe_rotate_for_new_day(now)
        with may_fail("sending what is unsent"):
            self.flush_unsent()
        with may_fail("the look at the sign-in"):
            self.watch_signin(now)
        self.answer_inbox()
        if not self.asleep() and not held and not self._ready():      # Operator's answer comes before a handoff
            self.maybe_rotate_when_full(now)
        self.apply_proposals()
        if self.stop.is_set():
            return 0
        ran = 0
        todo = list(self.scheduler.due(now, held=self.unreachable() or bool(self.holds())))
        if missed := self.scheduler.missed + [f"whatever {name} holds, which could not be understood" for name in store.ASIDE]:
            self.scheduler.missed = []
            store.ASIDE.clear()
            with may_fail("the daily log"):
                daylog.append("body", "not run: " + "; ".join(missed))
        try:
            while todo:
                self.conversation_grace()
                if self.stop.is_set():
                    break
                if todo[0].needs_model and (self.asleep() or self.holds()):      # an earlier one in this pass met a cap, an outage or the limit
                    self.scheduler.restore([todo.pop(0)], self.holds() or "the mind can't be reached")
                    continue
                if todo[0].needs_model:
                    self.hand_over_first()
                self.run_drive(todo.pop(0))      # from here on it is run_drive's to put back
                ran += 1
                if self.stop.is_set():
                    break
                self.answer_inbox()
                self.apply_proposals()   # clerical drives never pass check_requests; an approval still lands here
        finally:
            if todo:                     # the body is stopping, or something above raised
                self.scheduler.restore(todo)
        return ran

    def run(self, once: bool = False) -> int:
        threading.Thread(target=self._heartbeat_loop, name="heartbeat", daemon=True).start()
        threading.Thread(target=self._side_loop, name="side jobs", daemon=True).start()
        for ch in () if once else self.channels:
            threading.Thread(target=self.listen_loop, args=(ch,), name=f"{ch.name}-listener", daemon=True).start()
            log.info("listening on %s", ch.label)
        if not self.channels:
            log.warning("no channel is set up: the agent can act, but not hear or speak")
        with may_fail("picking up what the last body was doing"):
            self.recover()
        with may_fail("the look at what has changed in the runtime"):
            self.watch_runtime()
        with may_fail("the hello of the first day"):
            self.greet()
        log.info("body up · %s · self %s · housekeeping %s · home %s%s", self.session.engine.cli, self.cfg.self_model or "its own choice",
                 self.cfg.housekeeping_model or "its own choice", self.cfg.home, " · ONCE" if once else "")
        if once:
            ran = self.tick(datetime.now())
            log.info("once: %d drive(s) run", ran)
            return self.exit_code
        while not self.stop.is_set():
            try:
                self.tick(datetime.now())
            except Exception:  # noqa: BLE001
                log.exception("loop iteration crashed; continuing")
                time.sleep(10)
            self.rest(30)
            self.wake.clear()
        log.info("stop (exit %d)", self.exit_code)
        return self.exit_code

    def rest(self, seconds: float) -> None:
        """Until something wakes the body, or this long. In short waits, because on Windows a stop can't break into a long one."""
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > 0 and not self.wake.wait(timeout=min(left, 1)):
            pass


def _newest_command(engine, home: Path, since: float, session: str) -> str | None:
    """A command or a file tool that ran since then in this session, from the CLI's own record. None when there was none, or no record is kept. Other
    sessions in the home are none of the body's: Operator may have one open in a terminal, where no guard is asked."""
    from memory_mcp import sessions
    hooks = str(paths.runtime() / "hooks")
    if hooks not in sys.path:
        sys.path.append(hooks)
    import wire
    acts = set(wire.SHELLS) | wire.WRITERS
    for writer, f in sessions.transcripts(home):
        if writer.name != engine.name or not session or session not in str(f) or f.stat().st_mtime < since - 2:
            continue
        for at, who, text in writer.read_transcript(f):
            if who == "tool" and at.timestamp() >= since and re.split(r"\W", text.strip(), maxsplit=1)[0] in acts:
                return text
    return None


def _flag_reason(path: Path) -> str:
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("reason", ""))[:200]
    except (OSError, ValueError):
        return ""


def main() -> int:
    once = "--once" in sys.argv
    cfg = load()
    setup_logging(cfg.state_dir)
    for private in (cfg.state_dir, *paths.with_keys()):       # conversations, and keys
        with may_fail("closing it to the other users of this computer"):
            if private.exists():
                only_mine(private)
    lock = take_lock(cfg.state_dir)
    if lock is None:
        return 2
    if ended := procs.end_orphan(cfg.state_dir):
        log.warning(ended)
        daylog.append("body", ended)
    body = Body(cfg)
    try:
        body.install_guard()          # before the look at the boot file: for some engines it writes the one that points there
    except OutageError as e:
        log.error("%s", e)            # each breath tries again, and waits if it can't
    if trouble := body.session.engine.boot_trouble():
        log.error(trouble)

    def _stop(*_):
        log.info("stop requested")
        body.stop.set()
        body.wake.set()

    for s in ("SIGINT", "SIGTERM", "SIGBREAK"):           # the last: Ctrl+Break, or its window closed, on Windows
        if hasattr(signal, s):
            signal.signal(getattr(signal, s), _stop)
    try:
        return body.run(once=once)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:  # noqa: BLE001
        logging.getLogger("body").exception("CRASHED")
        sys.exit(1)
