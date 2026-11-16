"""Drives: a few appointed times a day, each a prompt into the persistent session.

config/drives.json entries:
  {"name": "morning", "at": "08:30", "window_min": 90, "days": [0..6], "kind": "self|housekeeping|script",
   "effort": "high", "prompt": "...", "script": "scripts/x.ps1", "task": "daily_summary", "needs_model": true}
A drive fires once per day, at or after `at`, within `window_min`. Missed ones are logged, not retried.
A window that runs past midnight stays open after it: the drive still fires, and is recorded, as the
day it started on. A usage-cap snooze holds every drive that needs a model; `needs_model` defaults to
false for scripts and true for everything else.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from .state import State

log = logging.getLogger("body.scheduler")


@dataclass
class Drive:
    name: str
    at: str
    window_min: int = 90
    days: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
    kind: str = "self"
    effort: str | None = None
    prompt: str = ""
    script: str | None = None
    task: str | None = None
    rotate_after: bool = False
    dom: int | None = None          # day of month, for monthly drives
    needs_model: bool = True        # held by a usage-cap snooze
    day: str | None = None          # set by due(): the day this firing belongs to, which mark() records
    wake: dict | None = None        # set by _due_wakeups: the wakeups.json entry, so restore() can put it back

    @classmethod
    def from_dict(cls, d: dict) -> "Drive":
        kind = d.get("kind", "self")
        return cls(
            name=d["name"], at=d["at"], window_min=int(d.get("window_min", 90)),
            days=tuple(d.get("days", [0, 1, 2, 3, 4, 5, 6])), kind=kind,
            effort=d.get("effort"), prompt=d.get("prompt", ""), script=d.get("script"),
            task=d.get("task"), rotate_after=bool(d.get("rotate_after", False)),
            dom=int(d["dom"]) if d.get("dom") else None,
            needs_model=bool(d.get("needs_model", kind != "script")),
        )


class Scheduler:
    """Drives come from one or more files: the body's config (clerical work) and Agent's own
    drives.json in their home (their rhythm). A name in a later file overrides the same name earlier."""

    def __init__(self, drives_files: Path | list[Path], state_dir: Path):
        self.drives_files = [drives_files] if isinstance(drives_files, Path) else list(drives_files)
        self.state_dir = state_dir
        self._mtimes: dict[Path, float] = {}
        self.drives: list[Drive] = []
        self.reload()

    def reload(self) -> None:
        mtimes = {}
        for f in self.drives_files:
            try:
                mtimes[f] = f.stat().st_mtime
            except FileNotFoundError:
                mtimes[f] = 0.0
        if mtimes == self._mtimes and self.drives:
            return
        merged: dict[str, Drive] = {}
        for f in self.drives_files:
            if not mtimes.get(f):
                continue
            try:
                for d in json.loads(f.read_text(encoding="utf-8")):
                    try:
                        drive = Drive.from_dict(d)
                    except (KeyError, ValueError, TypeError) as e:
                        log.warning("bad drive in %s skipped: %s", f.name, e)
                        continue
                    merged[drive.name] = drive
            except (OSError, ValueError) as e:
                log.warning("could not read %s: %s", f, e)
        self.drives = list(merged.values())
        self._mtimes = mtimes
        log.info("loaded %d drives from %s", len(self.drives), ", ".join(f.name for f in self.drives_files if mtimes.get(f)))

    def due(self, now: datetime) -> list[Drive]:
        self.reload()
        today = now.date()
        out: list[Drive] = []
        with State(self.state_dir) as db:
            snooze = db.get("snooze_until")
            snoozed = bool(snooze and snooze > now.isoformat())
            rest = db.get("rest_until")
            resting = bool(rest and rest > now.isoformat())   # Agent's own choice: drives hold, wake-ups don't
            for d in self.drives:
                # yesterday first: its late drives come before today's, and only a window that ran past
                # midnight is still open (a closed one was recorded as missed yesterday)
                for day in (today - timedelta(days=1), today):
                    hh, mm = map(int, d.at.split(":"))
                    start = datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm)
                    end = start + timedelta(minutes=d.window_min)
                    if day < today and end.date() <= day:
                        continue
                    if day.weekday() not in d.days or (d.dom and day.day != d.dom) or db.fired(d.name, day.isoformat()):
                        continue
                    if now < start:
                        continue
                    if now > end:
                        db.mark_drive(d.name, day.isoformat(), "missed", f"window closed at {end.strftime('%H:%M')}")
                        log.info("drive %s missed %s (window closed)", d.name, "today" if day == today else day.isoformat())
                        continue
                    if snoozed and d.needs_model:
                        continue
                    if resting and d.kind == "self":
                        continue
                    out.append(replace(d, day=day.isoformat()))
            if not snoozed:
                out.extend(self._due_wakeups(now))
        return out

    def _due_wakeups(self, now: datetime) -> list[Drive]:
        """Breaths Agent scheduled for itself. Consumed as they come due. A wake_me fires at its time;
        a wake_on fires when its process exits or its file holds the text, or at its deadline (`at`) if
        that never happens, saying which."""
        p = self.state_dir / "wakeups.json"
        if not p.exists():
            return []
        try:
            items = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        due, keep = [], []
        for w in items:
            try:
                at = datetime.fromisoformat(w["at"])
            except (KeyError, ValueError):
                continue
            if w.get("on"):
                happened = event_happened(w["on"])
                if happened or at <= now:
                    due.append({**w, "_happened": happened})
                else:
                    keep.append(w)
                continue
            if at <= now:
                due.append(w)
                every = int(w.get("every_min") or 0)
                if every > 0:   # a loop: re-arm from now, until cancel_wake
                    keep.append({**w, "at": (now + timedelta(minutes=every)).isoformat(timespec="minutes")})
            else:
                keep.append(w)
        if due:
            p.write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
        out = []
        for w in due:
            if w.get("on"):
                text = (f"What you asked to be woken for has happened: {w['_happened']} (noticed {now:%H:%M})."
                        if w["_happened"] else
                        f"Your wait ran out at {w['at'][11:16]}: {describe_event(w['on'])} has not happened yet.")
                orig = {k: v for k, v in w.items() if k != "_happened"}
                out.append(Drive(name=f"wake {w.get('id', '?')}", at=now.strftime("%H:%M"), window_min=24 * 60,
                                 kind="self", prompt=f"{text} Your note: {w.get('note', '')}", wake=orig))
                continue
            every = int(w.get("every_min") or 0)
            loop = (f" This repeats every {every} min (wake id {w.get('id')}; cancel_wake stops it when the task is done)."
                    if every > 0 else "")
            out.append(Drive(name=f"wake {w.get('id', '?')}", at=w["at"][11:16], window_min=24 * 60, kind="self",
                             prompt=f"You asked to be woken at {w['at'][11:16]}.{loop} Your note: {w.get('note', '')}",
                             wake=None if every > 0 else dict(w)))   # a loop is already re-armed in keep
        return out

    def restore(self, drives: list[Drive]) -> int:
        """Put back wakes that due() consumed but the body never ran (it stopped first, e.g. to restart
        after an approved proposal). A wake_on whose event has
        happened fires again at the next tick; a wake_me whose time has passed fires at once."""
        back = [d.wake for d in drives if d.wake]
        if not back:
            return 0
        p = self.state_dir / "wakeups.json"
        try:
            items = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        except (OSError, ValueError):
            items = []
        have = {w.get("id") for w in items}
        back = [w for w in back if w.get("id") not in have]
        p.write_text(json.dumps(items + back, ensure_ascii=False, indent=2), encoding="utf-8")
        for w in back:
            log.info("wake %s restored: consumed but not run before the body stopped", w.get("id"))
        return len(back)

    def mark(self, drive: Drive, now: datetime, status: str, detail: str = "") -> None:
        with State(self.state_dir) as db:
            db.mark_drive(drive.name, drive.day or now.date().isoformat(), status, detail)

    def snooze(self, until: datetime) -> None:
        with State(self.state_dir) as db:
            db.set("snooze_until", until.isoformat(timespec="seconds"))
        log.warning("drives snoozed until %s", until.isoformat(timespec="minutes"))


def describe_event(on: dict) -> str:
    if "pid" in on:
        return f"process {on['pid']} ({on.get('exe') or 'a process'}) exiting"
    want = on.get("contains")
    return f"{on.get('file')} existing" + (f" and holding {want!r}" if want else "")


def event_happened(on: dict) -> str:
    """A description of the event if it has happened, else ''."""
    if "pid" in on:
        from .procs import running
        return "" if running(int(on["pid"]), on.get("born")) else f"process {on['pid']} ({on.get('exe') or 'a process'}) has exited"
    p = Path(on.get("file") or "")
    if not on.get("file") or not p.exists():
        return ""
    want = on.get("contains") or ""
    if not want:
        return f"{p} exists"
    try:
        with p.open("rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 262144))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return f"{p.name} now holds {want!r}" if want in tail else ""
