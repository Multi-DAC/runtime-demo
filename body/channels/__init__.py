"""Where Operator and the agent write to each other: Telegram, Discord, a page on this computer. One file here for each;
AGENT_CHANNELS in .env names those in use, the usual one first.

They are one conversation. Whatever Operator writes, anywhere, lands in one inbox, and the answer goes to where they
wrote last. What the body or the agent says unasked goes there too, or, if that place doesn't reach somebody who isn't
looking at it, to the first that does. When a channel is down, another takes its place."""
from __future__ import annotations

import logging
import sqlite3
from importlib import import_module
from pathlib import Path

from .. import paths
from .base import SENT, Channel, Heard, chunks

log = logging.getLogger("body.channels")
NAMES = {"telegram": "Telegram", "discord": "Discord", "slack": "Slack", "matrix": "Matrix", "signal": "Signal", "email": "Email",
         "page": "Page"}


def label(name: str) -> str:
    """What people call it."""
    return find(name).label if name in NAMES else name


def find(name: str) -> type[Channel]:
    key = name.strip().lower()
    if key not in NAMES:
        raise ValueError(f"{name!r} in AGENT_CHANNELS is not a channel of this runtime; choose from {', '.join(NAMES)}")
    return getattr(import_module(f".{key}", __name__), NAMES[key])


def chosen() -> list[str]:
    """Those named in the .env, in its order. Where it names none: the one that is set up, as it was before there were others."""
    said = paths.ruled("AGENT_CHANNELS")
    if said.strip().lower() == "none":
        return []
    names = [n.strip().lower() for n in said.split(",") if n.strip()] if said else ["telegram"] if paths.ruled("TELEGRAM_CHAT_ID") else []
    return list(dict.fromkeys(names))


def belongings() -> set[str]:
    """The name of every key and setting that is some channel's."""
    return {k for n in NAMES for c in (find(n),) for k in (*c.keys, *c.spare, *c.settings, *c.optional)}


def settings(name: str) -> dict[str, str]:
    """What the .env says for this channel. Whose word counts is among it, so nothing else may say it (paths.ruled)."""
    c = find(name)
    return {**{k: paths.get(k).strip() for k in (*c.keys, *c.spare)}, **{k: paths.ruled(k).strip() for k in (*c.settings, *c.optional)}}


class Broke(str):
    """Why a message stopped halfway, and what of it has not arrived."""

    def __new__(cls, why: str, rest: str):
        self = super().__new__(cls, why)
        self.rest = rest
        return self


class Channels:
    """All of them together, for whoever has something to say to Operator."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.all: list[Channel] = []
        for name, have in cfg.channels.items():
            kind = find(name)
            if lacks := kind.missing(have):
                log.error("%s is named in AGENT_CHANNELS and lacks %s: the setup asks for it", kind.label, ", ".join(lacks))
                continue
            self.all.append(kind(have, cfg.state_dir, cfg.home / "memory" / "media", cfg.whisper_model))

    def __len__(self) -> int:
        return len(self.all)

    def __iter__(self):
        return iter(self.all)

    def named(self, name: str) -> Channel | None:
        return next((c for c in self.all if name.strip().lower() in (c.name, c.label.lower())), None)

    def usual(self) -> Channel | None:
        """Where something unasked is said."""
        from ..state import State
        try:
            with State(self.cfg.state_dir) as db:
                last = self.named(db.get("last_channel") or "")
        except sqlite3.Error:
            last = None
        return last if last and last.reaches else next((c for c in self.all if c.reaches), last or next(iter(self.all), None))

    def _order(self, to: str) -> list[Channel]:
        """The one it is meant for, then those that can take its place."""
        first = self.named(to) or self.usual()
        return [first, *(c for c in self.all if c is not first and c.reaches)] if first else []

    def send(self, text: str, to: str = "") -> tuple[bool, str]:
        """(whether it went, what to say of that). Never raises. Another channel takes over only when nothing of it has arrived on the first."""
        said, why = "", "no channel is set up (AGENT_CHANNELS in .env; the setup asks)"
        for n, c in enumerate(self._order(to)):
            ok, detail = c.send(said + text)
            if ok:
                self._keep(c, text)
                return True, f"{detail} on {c.label}" + (f", since {why}" if n else "")
            if not n:
                why, said = f"{detail}", f"({c.label} didn't take this.)\n\n"
            if (m := SENT.search(detail)) and int(m[1]):          # part of it is there. The outbox goes on with the rest
                return False, Broke(f"{detail} on {c.label}", "\n\n".join(chunks((said + text).strip(), c.limit)[int(m[1]):]))
            if not m:
                break
        return False, why

    def tell(self, text: str, to: str = "", answers: tuple[str, ...] = ()) -> tuple[str, int] | None:
        """Send what Operator has to have seen before a yes to it can count: (the channel, its place in the chat), or None when it did not arrive
        on any channel where a yes counts."""
        first = self._order(to)
        for c in [*first, *(c for c in self.all if c not in first)]:
            if c.approves and (order := c.tell(text, answers)) is not None:
                self._keep(c, text)
                if not c.reaches and c.name != to and (loud := next((x for x in self.all if x.reaches), None)):
                    loud.send(f"[runtime] A question is waiting for you on {c.label}.")
                return c.name, order
        return None

    def send_file(self, path: Path, caption: str = "", kind: str | None = None, to: str = "") -> tuple[bool, str]:
        why = "no channel is set up"
        for n, c in enumerate(self._order(to)):
            ok, detail = c.send_file(path, caption, kind)
            if ok:
                self._keep(c, caption, str(path))
                return True, f"{detail} on {c.label}"
            why = why if n else f"{c.label}: {detail}"
        return False, why

    def limit(self, to: str = "") -> int:
        """How much one message holds there."""
        return next((c.limit for c in self._order(to)), 4000)

    def speak(self, text: str, to: str = "") -> str:
        c = next(iter(self._order(to)), None)
        return c.speak(text, self.cfg.home / "memory" / "media" / "voice-out", self.cfg.voice) if c else ""

    def _keep(self, c: Channel, text: str, file: str = "") -> None:
        """What was said to Operator and where, for the page that shows the whole conversation."""
        if c.records:
            return
        from ..state import State
        try:
            with State(self.cfg.state_dir) as db:
                db.said(c.name, text, file)
        except sqlite3.Error as e:
            log.warning("what was said on %s is not in the record: %s", c.label, e)


__all__ = ["Channel", "Channels", "Heard", "NAMES", "chosen", "find", "settings"]
