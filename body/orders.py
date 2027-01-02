"""A few words of Operator's to the body itself. No mind is asked, so they work while it is away, or is what the trouble is:

    /stop      ends what the agent is doing now, and nothing starts by itself until /go
    /pause     lets that finish; nothing starts by itself until /go
    /go        as before
    /status    how it is
    /show      a proposal with every line that it would change (/show <id>, where more than one waits)

Messages are answered in a pause as at any other time. (! does in place of /, since some apps keep / for themselves.)
AGENT_DAY_TOKENS makes the same kind of pause by itself, until midnight, once the day has used that much."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path

from . import paths, store
from .state import State

WORDS = ("stop", "pause", "go", "status", "show")


def read(text: str) -> str:
    """Which of them this message is, or "": it must hold that word and nothing else, but for the id after `show`."""
    if m := re.fullmatch(r"[/!]show(?:@\w+)?\s+([\w.-]+)", text.strip(), re.I):
        return f"show {m[1]}"
    m = re.fullmatch(r"[/!](\w+)(@\w+)?", text.strip())             # Telegram adds @ and the bot's name
    return m[1].lower() if m and m[1].lower() in WORDS else ""


def weigh(usage: dict) -> int:
    """The tokens of one run. One that is read from the cache counts a tenth, about as much as it costs."""
    return sum(usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "output_tokens")) + (usage.get("cache_read_input_tokens") or 0) // 10


def note_clerk(db: State, day: str, usage: dict) -> None:
    """Clerks' runs are no breaths, and cost as much."""
    with db.conn:                        # in one step: two that end at the same time are two processes
        db.conn.execute("INSERT INTO kv (key, value) VALUES ('clerks', :day || ' ' || :n) ON CONFLICT (key) DO UPDATE SET value = :day || ' ' || "
                        "(:n + CASE WHEN substr(value, 1, length(:day) + 1) = :day || ' ' THEN CAST(substr(value, length(:day) + 2) AS INTEGER) ELSE 0 END)",
                        {"day": day, "n": weigh(usage)})


def spent(db: State, day: str) -> int:
    """What the day has used, weighed as above. What a breath that failed had used by then is not known."""
    r = db.conn.execute("SELECT SUM(COALESCE(input_tokens, 0) + COALESCE(cache_create, 0) + COALESCE(output_tokens, 0) + COALESCE(cache_read, 0) / 10) "
                        "FROM breaths WHERE ended >= ?", (day,)).fetchone()
    was, _, n = (db.get("clerks") or "").partition(" ")
    return int(r[0] or 0) + (int(n) if was == day else 0)


def limit() -> int:
    """AGENT_DAY_TOKENS. 0: none. -1: it can't be read, and then nothing starts rather than everything."""
    return tokens(paths.ruled("AGENT_DAY_TOKENS", "0"))


def tokens(said: str) -> int:
    """5000000, 5,000,000, 5M or 500k; -1 for what is no number."""
    m = re.fullmatch(r"(\d{1,3}(?:[ _,.]\d{3})+|\d+)\s*([kKmM]?)", said.strip())
    return int(re.sub(r"\D", "", m[1])) * {"": 1, "k": 1000, "m": 1_000_000}[m[2].lower()] if m else -1


def held(db: State, now: datetime) -> str:
    """Why nothing starts by itself now, in a few words; "" when nothing is in the way."""
    if since := db.get("paused"):
        return f"paused by you since {since[5:16].replace('T', ' ')}"
    day, most = now.date().isoformat(), limit()
    if most < 0:
        return "AGENT_DAY_TOKENS in .env is not a number"
    if most and db.get("limit_lifted") != day and (n := spent(db, day)) >= most:
        return f"today's limit is reached: {n:,} of {most:,} tokens"
    return ""


def pause(db: State, now: datetime) -> None:
    if not db.get("paused"):
        db.set("paused", now.isoformat(timespec="seconds"))


def go(db: State, now: datetime) -> str:
    """Ends the pause, and lifts a limit that is reached for the rest of the day. Returns what it did."""
    was = held(db, now)
    db.set("paused", "")
    if over := held(db, now):
        db.set("limit_lifted", now.date().isoformat())
        return f"Going on, though {over}. The limit holds again from midnight."
    return "Going on." if was else "Nothing was held."


def status(state_dir: Path, home: Path, busy: str, mind: str, coming: list[str], now: datetime) -> str:
    """How it is, in a few lines."""
    day = now.date().isoformat()
    with State(state_dir) as db:
        why, used = held(db, now), spent(db, day)
        n = db.conn.execute("SELECT COUNT(*) FROM breaths WHERE ended >= ?", (day,)).fetchone()[0]
        last = db.conn.execute("SELECT ended, label FROM breaths ORDER BY id DESC LIMIT 1").fetchone()
        waits = len(db.unanswered())
        capped = (db.get("snooze_until") or "") > now.isoformat() and db.get("snooze_until")[11:16]
    from . import proposals, side
    asked = proposals.summary(home)["open"]
    return "\n".join(filter(None, (
        f"Now: {busy or 'nothing'}" + (f". NOTHING STARTS BY ITSELF: {why}" if why else ""),
        f"Model: {mind}" + (f", at its usage limit, tried again at {capped}" if capped else ""),
        f"Today: {n} runs, {used:,} tokens" + (f" of {most:,}" if (most := limit()) > 0 else "") + (f"; the last ended {last[0][5:16].replace('T', ' ')} ({last[1]})" if last else ""),
        f"Beside it: {'; '.join(beside)}" if (beside := side.in_words(state_dir, now)) else "",
        f"Next: {'; '.join(coming)}" if coming else "",
        f"Messages waiting: {waits}" if waits else "",
        f"Proposals waiting: {', '.join(asked)}" if asked else "")))
