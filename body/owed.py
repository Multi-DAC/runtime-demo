"""What is owed a breath and has had trouble getting one.

One record for each message, wake or day's drive whose breath is running or has broken off. It is on disk, so a
restart, a kill or a power cut forgets neither how often a thing was tried nor that some of its work may stand.
A record holds:
  started  its breath is running (or was, when the body stopped)
  at, why  when and how the last one broke off
  began    one of them had got to work before it did, so the next is told to look first
  tries    how many failed for a reason of their own; there is an end to these, except for a loop, which only says so
  kills    how many times the body itself ended while it ran; a loop has an end to these too
  met      how many times in a row it ended in the words of a usage cap or an outage; there is no end to these
  until    not before then
  apart    it waits by itself while the rest go ahead, and nothing is counted (Body.whose_fault)
  alone    a message that is answered in a breath of its own from now on"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

from .store import Kept

log = logging.getLogger("body.owed")
KEEP = timedelta(days=30)


def stamp(t: datetime) -> str:
    return t.isoformat(timespec="microseconds")


class Owed:
    def __init__(self, state_dir: Path):
        old = stamp(datetime.now() - KEEP)
        self.done: set[str] = set()          # finished with while the file could not be read

        def join(found: dict, have: dict) -> dict:
            return {**{k: r for k, r in found.items() if k not in self.done
                       and isinstance(r, dict) and max(r.get("at", ""), r.get("started", "")) > old}, **have}
        self.file = Kept(state_dir / "owed.json", {}, join)

    @property
    def items(self) -> dict[str, dict]:
        return self.file.data

    def get(self, key: str) -> dict:
        return self.items.get(key, {})

    def start(self, keys: list[str], now: datetime) -> None:
        for k in keys:
            self.items.setdefault(k, {})["started"] = stamp(now)
        self.file.save()

    def broke(self, key: str, at: datetime, why: str, began: bool, **more) -> dict:
        """Its breath broke off. `more`: tries, kills, met, until, apart, alone."""
        r = self.items.setdefault(key, {})
        for k in ("started", "until", "apart"):
            r.pop(k, None)
        r.update(at=stamp(at), why=" ".join(why.split())[:200], began=bool(began or r.get("began")), **more)
        self.file.save()
        return r

    def over(self, keys: list[str]) -> None:
        """Finished with."""
        if self.file.unread:
            self.done.update(keys)
        known = [k for k in keys if self.items.pop(k, None) is not None]
        if known:
            self.file.save()

    def waits(self, key: str, now: datetime) -> bool:
        return self.get(key).get("until", "") > stamp(now)

    def mind_is_back(self) -> None:
        """A breath has got through, so what was waiting apart need not wait longer."""
        apart = [r for r in self.items.values() if r.pop("apart", None)]
        for r in apart:
            r.pop("until", None)
        if apart:
            self.file.save()

    def interrupted(self) -> list[str]:
        return [k for k, r in self.items.items() if r.get("started")]

    def note(self, keys: list[str]) -> str:
        """For the prompt of the next breath, when an earlier one had got to work."""
        rs = [r for r in map(self.get, keys) if r.get("began")]
        if not rs:
            return ""
        r = max(rs, key=lambda r: r["at"])
        return (f"(A breath for this at {r['at'][11:16]} broke off: {r['why']}. Whatever it had done stands: check "
                "before doing it again.)")
