"""The body's main loop.

  poller thread: Telegram long-poll -> inbox (persisted before the offset advances)
  main thread:   drain inbox -> due drives -> one breath at a time -> rotate at handoff

Exit codes for scripts/start.ps1:  0 clean stop · 2 refused (another body holds the lock) · other = crash.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import shutil
import signal
import sys
import threading
import time
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
# Run as `python body\main.py` (scripts/start.ps1), sys.path[0] is body/, so body/secrets.py shadows
# the stdlib `secrets` for everything imported below: edge_tts/drm.py needs secrets.token_hex, and
# voice messages fail with "module 'secrets' has no attribute 'token_hex'" otherwise.
# The script directory is not a package root; drop it.
_BODY = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _BODY]
sys.path.insert(0, str(RUNTIME))

from body import daylog, housekeeping, proposals, sync  # noqa: E402
from body.config import Config, load  # noqa: E402
from body.scheduler import Drive, Scheduler  # noqa: E402
from body.session import BreathError, CapError, Session  # noqa: E402
from body.state import State  # noqa: E402
from body.telegram import Telegram  # noqa: E402
from memory_mcp import index  # noqa: E402

log = logging.getLogger("body")
POLL_TIMEOUT = 25
NEW_DAY_HOUR = 4          # a session older than today rotates after this hour if no handoff closed it
CAP_NOTICE_EVERY = timedelta(hours=6)
INBOUND_NOTICE_EVERY = timedelta(hours=1)   # a flapping webhook must not turn into a stream of alerts
INBOX_SETTLE_S = 3        # a message Telegram split, or a burst, lands within this; read it whole


def setup_logging(state_dir: Path) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(state_dir / "body.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[fh, sh])
    logging.getLogger("httpx").setLevel(logging.WARNING)


# ------------------------------------------------------------------ sole actor
def _pid_alive(pid: int) -> bool:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def take_lock(state_dir: Path) -> Path | None:
    lock = state_dir / "body.lock"
    if lock.exists():
        try:
            pid = int(lock.read_text().strip())
        except ValueError:
            pid = 0
        if pid and pid != os.getpid() and _pid_alive(pid):
            print(f"[REFUSING TO START] another body holds {lock} (pid {pid})", file=sys.stderr)
            return None
    lock.write_text(str(os.getpid()))
    return lock


# ------------------------------------------------------------------ helpers
SYNC_FAILED = ("ADD FAILED", "commit failed", "PUSH FAILED", "sync error")
sync_note = ""         # set by Body.note_sync while the self sync is failing; every header carries it
postbox_note = ""      # set by Body.note_postbox while a file in the post box has not been in a breath's header


def header(now: datetime, source: str) -> str:
    post = f" · {postbox_note}" if postbox_note else ""
    warn = f" · {sync_note}" if sync_note else ""
    return f"[{now.strftime('%Y-%m-%d %a %H:%M')} · Day {index.day_number(now.date())} · {source}{post}{warn}]"


def postbox_text(names: list[str]) -> str:
    """The header's words for files waiting in the post box. Another agent chose the names, so only letters,
    digits, dot, dash, underscore and space pass: a name cannot close the header's bracket or add a line."""
    if not names:
        return ""
    shown = ", ".join(re.sub(r"[^\w.\- ]", "?", n)[:80] for n in names[:2])
    more = f" +{len(names) - 2} more" if len(names) > 2 else ""
    return f"post box: {len(names)} new ({shown}{more})"


def compose_inbox_prompt(pending: list[dict], now: datetime) -> tuple[str, str]:
    """One prompt for everything unanswered. Several messages are shown in order with their times."""
    sender = pending[0]["sender"]
    if len(pending) == 1:
        m = pending[0]
        late = ""
        try:
            if now - datetime.fromisoformat(m["received"]) > timedelta(minutes=10):
                late = f" (received {m['received'][11:16]}, answered late)"
        except ValueError:
            pass
        return f"{header(now, 'Telegram from ' + sender + late)}\n\n{m['text']}", f"msg {m['update_id']}"
    parts = [f"[{m['received'][11:16]}] {m['text']}" for m in pending]
    prompt = (f"{header(now, f'Telegram from {sender}, {len(pending)} messages since your last reply')}\n\n"
              + "\n\n".join(parts))
    return prompt, f"msgs {pending[0]['update_id']}-{pending[-1]['update_id']}"


def in_quiet_hours(cfg: Config, now: datetime) -> bool:
    h = now.hour
    return h >= cfg.quiet_start or h < cfg.quiet_end


class Body:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.session = Session(cfg)
        self.scheduler = Scheduler([cfg.drives_file, cfg.home / "drives.json"], cfg.state_dir)
        self.tg = (Telegram(cfg.telegram_token, cfg.telegram_chat_id, cfg.state_dir,
                            media_dir=cfg.home / "memory" / "telegram" / "media",
                            whisper_model=cfg.whisper_model)
                   if cfg.telegram_token and cfg.telegram_chat_id else None)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.last_cap_notice: datetime | None = None
        self.last_inbound_notice: datetime | None = None
        self.consecutive_errors = 0
        self.sync_failures = 0
        self.exit_code = 0
        self.busy: tuple[str, str] | None = None      # (kind, label) while a breath runs
        self.busy_notified = False
        self.last_exchange_at: datetime | None = None
        self.msg_hold_until: datetime | None = None

    def _heartbeat_loop(self) -> None:
        while not self.stop.is_set():
            self.heartbeat()
            self.stop.wait(30)

    def _effort_pref(self) -> str | None:
        p = self.cfg.state_dir / "effort.json"
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("level") if p.exists() else None
        except (OSError, ValueError):
            return None

    def _model_pref(self) -> str | None:
        p = self.cfg.state_dir / "model.json"
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("model") if p.exists() else None
        except (OSError, ValueError):
            return None

    def _breathe(self, prompt: str, *, kind: str, label: str, effort: str | None = None):
        """One breath as the self, falling back to the fallback mind if the self's is capped."""
        effort = self._effort_pref() or effort   # Agent's own settings outrank the drive's
        model = self._model_pref() or self.cfg.self_model
        self.busy = (kind, label)
        self.busy_notified = False
        try:
            try:
                return self.session.breathe(prompt, kind=kind, label=label, effort=effort, model=model)
            except CapError:
                fb = self.cfg.fallback_model
                if not fb or fb == model:
                    raise
                log.warning("usage cap on %s; retrying this breath on %s", model, fb)
                return self.session.breathe(prompt, kind=kind, label=label, effort=effort, model=fb)
        finally:
            self.busy = None

    # ---------------------------------------------------------- liveness + requests
    def heartbeat(self) -> None:
        try:
            (self.cfg.state_dir / "heartbeat.json").write_text(json.dumps({
                "ts": datetime.now().isoformat(timespec="seconds"), "pid": os.getpid(),
                "last_breath": self.session.state.get("last_label")}), encoding="utf-8")
        except OSError:
            pass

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

    def _check_inbound_health(self) -> None:
        """Inbound can die while outbound still works — so say it on the channel that still works."""
        if self.tg is None:
            return
        if self.tg.inbound_ok_again:
            self.tg.inbound_ok_again = False
            log.info("telegram inbound recovered")
            daylog.append("body", "telegram inbound recovered")
            self.tg.send("[body] Telegram inbound is working again.")
        description, self.tg.inbound_fault = self.tg.inbound_fault, None
        if not description:
            return
        log.error("telegram inbound blocked: %s", description)
        daylog.append("body", f"telegram inbound blocked: {description}")
        now = datetime.now()
        if self.last_inbound_notice and now - self.last_inbound_notice < INBOUND_NOTICE_EVERY:
            return
        self.last_inbound_notice = now
        reclaimed = self.tg.delete_webhook() if "webhook" in description.lower() else False
        if reclaimed:
            log.info("deleteWebhook: inbound channel reclaimed")
            daylog.append("body", "deleteWebhook: inbound channel reclaimed")
        self.tg.send("[body] I am not receiving Telegram messages — " + description
                     + (" Deleted the webhook; inbound should resume." if reclaimed
                        else " Anything you send is not reaching me."))

    # ---------------------------------------------------------- telegram poller
    def poll_loop(self) -> None:
        assert self.tg is not None
        with State(self.cfg.state_dir) as db:
            offset = db.get("tg_offset")
            offset = int(offset) if offset else None
        while not self.stop.is_set():
            updates = self.tg.get_updates(offset, timeout=POLL_TIMEOUT)
            self.heartbeat()
            self._check_inbound_health()
            for u in updates:
                offset = u["update_id"] + 1
                msg = self.tg.normalize(u)
                if not msg:
                    continue
                if msg["chat_id"] != str(self.cfg.telegram_chat_id):
                    log.warning("ignored message from chat %s (%s)", msg["chat_id"], msg["sender"])
                    continue
                text = msg["text"]
                if msg["media"]:
                    text = (text + "\n" if text else "") + "\n".join(f"[attached: {m}]" for m in msg["media"])
                if not text.strip():
                    continue
                verdicts, bookkeeping = ([], False) if msg["media"] else proposals.settle_all(self.cfg.home, text)
                if verdicts:
                    daylog.append(msg["sender"], text)
                    for pid, outcome in verdicts:
                        log.info("proposal %s: %s", pid, outcome)
                        daylog.append("body", f"proposal {pid} {outcome}")
                    self.tg.send("[body] " + "; ".join(f"proposal {pid}: {outcome}" for pid, outcome in verdicts) + ".")
                    if bookkeeping:   # `ok <id>`: bookkeeping, not conversation
                        with State(self.cfg.state_dir) as db:
                            db.set("tg_offset", offset)
                        self.wake.set()   # the main loop applies an approval at its next gap between breaths
                        continue
                with State(self.cfg.state_dir) as db:
                    if db.enqueue(msg["update_id"], msg["sender"], text, msg):
                        log.info("inbound from %s (%d chars)", msg["sender"], len(text))
                        if not verdicts:
                            daylog.append(msg["sender"], text)
                        self._maybe_busy_notice()
                    db.set("tg_offset", offset)   # persisted only after the message itself is
                self.wake.set()
            if updates:
                with State(self.cfg.state_dir) as db:
                    db.set("tg_offset", offset)

    def _maybe_busy_notice(self) -> None:
        """One short line to Operator when a message lands mid-drive. Never while a reply is in progress."""
        busy = self.busy
        if not busy or busy[0] != "drive" or self.busy_notified or not self.tg:
            return
        self.busy_notified = True
        self.tg.send(f"[body] Agent is in the middle of a drive ({busy[1]}) and will answer as soon as it finishes.")

    # ---------------------------------------------------------- breaths
    def _pending(self) -> list[dict]:
        with State(self.cfg.state_dir) as db:
            return [dict(r) for r in db.unanswered()]

    def answer_inbox(self) -> None:
        """Everything Operator has sent since the last reply goes into ONE breath: a message Telegram
        split, or several sent while a drive ran, arrive together and get one answer."""
        self.note_postbox()
        if self.msg_hold_until and datetime.now() < self.msg_hold_until:
            return
        pending = self._pending()
        if not pending:
            return
        # let a multi-part send finish landing before we read it
        for _ in range(INBOX_SETTLE_S * 2):
            newest = max(datetime.fromisoformat(m["received"]) for m in pending)
            if (datetime.now() - newest).total_seconds() >= INBOX_SETTLE_S:
                break
            time.sleep(0.5)
            pending = self._pending()
        now = datetime.now()
        prompt, label = compose_inbox_prompt(pending, now)
        ids = [m["update_id"] for m in pending]
        try:
            res = self._breathe(prompt, kind="telegram", label=label)
        except CapError as e:
            self.on_cap(e)
            self.msg_hold_until = datetime.now() + timedelta(minutes=5)
            return   # left unanswered; retried after the hold
        except BreathError as e:
            log.error("breath failed for %s: %s", label, e)
            self.consecutive_errors += 1
            with State(self.cfg.state_dir) as db:
                for uid in ids:
                    db.answered(uid, error=str(e)[:300])
            if self.tg and self.consecutive_errors <= 2:
                self.tg.send(f"[body] Agent's reply failed: {str(e)[:200]}. Logged; the message is kept in the log.")
            return
        self.consecutive_errors = 0
        self.record(res, "telegram", label, sync_after=False)   # the reply goes first; the sync can take a while
        self.last_exchange_at = datetime.now()
        with State(self.cfg.state_dir) as db:
            for uid in ids:
                db.answered(uid)
        if res.text.strip():
            if self.tg:
                ok, detail = self.tg.send(res.text, voice=self.cfg.voice_every_message,
                                          voice_dir=self.cfg.home / "memory" / "telegram" / "media" / "voice-out",
                                          voice_name=self.cfg.voice)
                if not ok:
                    log.error("send failed: %s", detail)
        else:
            log.warning("empty reply to %s", label)
        self.note_sync(sync.sync_self(self.cfg.home, f"telegram {label}"))
        self.check_requests()
        if not self.stop.is_set() and self._pending():
            self.answer_inbox()   # something arrived while we were answering

    def run_drive(self, d: Drive) -> None:
        now = datetime.now()
        log.info("drive %s (%s)", d.name, d.kind)
        try:
            if d.kind == "script" and d.script:
                detail = housekeeping.run_script(self.cfg, d.script)
                self.scheduler.mark(d, now, "ok", detail)
                return
            if d.kind == "housekeeping" and d.task:
                detail = housekeeping.TASKS[d.task](self.cfg)
                self.scheduler.mark(d, now, "ok", detail)
                return
            if d.name == "handoff":
                self.archive_handoff(now)
            self.note_postbox()
            prompt = f"{header(now, 'drive: ' + d.name)}\n\n{d.prompt.strip()}"
            daylog.append(f"drive {d.name}", d.prompt.strip()[:400])
            res = self._breathe(prompt, kind="drive", label=d.name, effort=d.effort)
            self.record(res, "drive", d.name)
            self.scheduler.mark(d, now, "ok", f"{res.turns} turns")
            if d.rotate_after:
                self.session.rotate(f"handoff ({d.name})")
            self.check_requests()
        except CapError as e:
            # not marked: the drive stays due inside its window and is retried after the snooze
            self.on_cap(e)
        except BreathError as e:
            self.scheduler.mark(d, now, "error", str(e)[:200])
            log.error("drive %s failed: %s", d.name, e)
        except Exception as e:  # noqa: BLE001
            self.scheduler.mark(d, now, "error", repr(e)[:200])
            log.exception("drive %s crashed", d.name)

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

    def record(self, res, kind: str, label: str, sync_after: bool = True) -> None:
        """Log the breath and its words, then commit the home. A Telegram reply passes sync_after=False and
        syncs after sending, so a slow sync cannot hold the reply back."""
        u = res.usage or {}
        with State(self.cfg.state_dir) as db:
            db.record_breath(started=None, ended=datetime.now().isoformat(timespec="seconds"), kind=kind, label=label,
                             model=res.model, session=res.session_id, ok=int(res.ok),
                             input_tokens=u.get("input_tokens"), cache_read=u.get("cache_read_input_tokens"),
                             cache_create=u.get("cache_creation_input_tokens"), output_tokens=u.get("output_tokens"),
                             cost_usd=res.cost_usd, turns=res.turns, note=None)
        self.postbox_shown()
        if res.text.strip():
            daylog.append("Agent", res.text)
        if sync_after:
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

    def on_cap(self, e: CapError) -> None:
        until = datetime.now() + timedelta(minutes=self.cfg.cap_snooze_min)
        log.warning("usage cap on both minds: %s (hint: %s)", str(e)[:200].replace("\n", " "), e.reset_hint)
        self.scheduler.snooze(until)
        if self.last_cap_notice is None or datetime.now() - self.last_cap_notice > CAP_NOTICE_EVERY:
            hint = f" — {e.reset_hint}" if e.reset_hint else ""
            # Once per CAP_NOTICE_EVERY: a line in the daily log, so the day's record says why it is
            # empty, and the same line to Operator, with the send's outcome logged either way.
            daylog.append("body", f"usage cap on both minds{hint}; Agent is asleep until it lifts and drives are snoozed")
            if self.tg:
                ok, detail = self.tg.send(f"[body] Agent's usage cap is reached{hint}. "
                                          f"Your messages are kept and will be answered when it lifts.")
                log.info("cap notice to Operator: %s (%s)", "sent" if ok else "NOT sent", detail)
            self.last_cap_notice = datetime.now()

    # ---------------------------------------------------------- rotation
    def maybe_rotate_for_new_day(self, now: datetime) -> None:
        s = self.session.state
        if s.get("id") and s.get("day") and s["day"] != now.date().isoformat() and now.hour >= NEW_DAY_HOUR:
            if s.get("breaths", 0) > 0:
                # give yesterday's Agent the chance to hand off before the session closes
                try:
                    self.archive_handoff(now)
                    prompt = f"{header(now, 'drive: handoff (late)')}\n\n{self.LATE_HANDOFF.format(now=now.strftime('%A %H:%M'))}"
                    daylog.append("drive handoff (late)", "yesterday's session is still open; writing the handoff before it closes")
                    res = self._breathe(prompt, kind="drive", label="handoff (late)", effort="medium")
                    self.record(res, "drive", "handoff (late)")
                except BreathError as e:
                    log.error("late handoff failed: %s", e)
            self.session.rotate("new day (the nightly handoff did not close the previous session)")

    # ---------------------------------------------------------- main
    def conversation_grace(self) -> None:
        """After an exchange with Operator, wait a little for a follow-up before starting a drive,
        answering anything that arrives. The drive then runs to completion; later messages queue."""
        while not self.stop.is_set():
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
            remaining = self.cfg.conversation_grace_s - (datetime.now() - last).total_seconds()
            if remaining <= 0:
                return
            self.wake.wait(timeout=min(remaining, 30))
            self.wake.clear()
            self.answer_inbox()   # refreshes last_exchange_at if something was answered
            self.apply_proposals()   # an `ok <id>` that landed during the wait is applied now, not after the drive

    def apply_proposals(self) -> None:
        """Approved proposals that carry replacement files get applied, tested, committed; restart if code changed."""
        try:
            from body import apply
            results = apply.apply_approved(self.cfg, notify=(self.tg.send if self.tg else None))
        except Exception:  # noqa: BLE001
            log.exception("applying proposals crashed")
            return
        for pid, ok, detail, needs_restart in results:
            daylog.append("body", f"proposal {pid} {'applied' if ok else 'FAILED to apply'}: {detail}")
            if ok and needs_restart:
                log.info("proposal %s changed the body; restarting", pid)
                self.exit_code = 3
                self.stop.set()
                self.wake.set()

    def tick(self, now: datetime) -> int:
        """One pass: rotate if a new day, answer the inbox, run due drives with conversation between them."""
        self.heartbeat()
        self.maybe_rotate_for_new_day(now)
        self.answer_inbox()
        self.apply_proposals()
        if self.stop.is_set():
            return 0
        ran = 0
        drives = self.scheduler.due(now)
        for i, d in enumerate(drives):
            if self.stop.is_set():
                self.scheduler.restore(drives[i:])
                break
            self.conversation_grace()
            if self.stop.is_set():
                self.scheduler.restore(drives[i:])
                break
            self.run_drive(d)
            ran += 1
            if self.stop.is_set():
                self.scheduler.restore(drives[i + 1:])
                break
            self.answer_inbox()
            self.apply_proposals()   # clerical drives never pass check_requests; an approval still lands here
        return ran

    def run(self, once: bool = False) -> int:
        threading.Thread(target=self._heartbeat_loop, name="heartbeat", daemon=True).start()
        if self.tg and not once:
            threading.Thread(target=self.poll_loop, name="telegram-poller", daemon=True).start()
            log.info("Telegram inbound live (chat %s)", self.cfg.telegram_chat_id)
        elif not self.tg:
            log.warning("Telegram NOT configured: the body can act but not hear or speak on Telegram")
        log.info("body up · self %s · housekeeping %s · home %s%s", self.cfg.self_model,
                 self.cfg.housekeeping_model, self.cfg.home, " · ONCE" if once else "")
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
            self.wake.wait(timeout=30)
            self.wake.clear()
        log.info("stop (exit %d)", self.exit_code)
        return self.exit_code


def _flag_reason(path: Path) -> str:
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("reason", ""))[:200]
    except (OSError, ValueError):
        return ""


def main() -> int:
    once = "--once" in sys.argv
    cfg = load()
    setup_logging(cfg.state_dir)
    lock = take_lock(cfg.state_dir)
    if lock is None:
        return 2
    body = Body(cfg)

    def _stop(*_):
        log.info("stop requested")
        body.stop.set()
        body.wake.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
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
