"""How the agent talks, kept in its own words, for a mind that didn't write them.

What the agent knows is in its files, and another mind that reads them knows it too. How it talks was nowhere: it came from the mind, and it went
with it (docs/EXAM.md has the figures). So when the mind changes, some of the agent's own exchanges from before go into identity/voice.md, and the
orientation shows them to any mind but the one that wrote them. The file is the agent's; what it takes out or puts in stays so."""
from __future__ import annotations

import bisect
import re
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from . import store

FILE = Path("identity") / "voice.md"
EXCHANGES, FEWEST = 8, 3
DAYS_BACK = 120
WORK = re.compile(r"```|^\s*(?:#|\||[-*+]\s|\d+[.)]\s)|https?://", re.M)      # a list, a table, code: that is how work looks, with anybody


def writers(state: Path) -> Callable[[datetime], str]:
    """Which mind was at work at a given moment, from the record of breaths; "" where it says nothing. One mind steps in for another that is
    capped, so the log of a month can be by several."""
    from .state import State
    try:
        with State(state) as db:
            rows = [(r["started"], r["ended"], r["model"]) for r in db.conn.execute("SELECT started, ended, model FROM breaths WHERE model > '' AND ended > '' ORDER BY started")]
    except sqlite3.Error:
        rows = []
    starts = [r[0] for r in rows]

    def at(t: datetime) -> str:
        n = bisect.bisect_right(starts, t.isoformat()) - 1
        return rows[n][2] if n >= 0 and t - datetime.fromisoformat(rows[n][1]) < timedelta(minutes=5) else ""
    return at


def exchanges(home: Path) -> list[tuple[datetime, str, str]]:
    """(when, what Operator said, what the agent answered) where the two of them were only talking, the newest first."""
    from .boot import _log_entries
    out = []
    for p in sorted((home / "memory").glob("????-??-??.md"), reverse=True)[:DAYS_BACK]:
        try:
            rows = _log_entries(p, date.fromisoformat(p.stem), as_written=True)
        except (OSError, ValueError):
            continue
        for (_, who, said), (at, then, answer) in reversed(list(zip(rows, rows[1:]))):
            if (who, then) == ("Operator", "Agent") and 8 <= len(said) <= 300 and 30 <= len(answer) <= 700 and not said.startswith("/") and not WORK.search(answer):
                out.append((at, said, answer))
    return out


def pick(rows: list[tuple[datetime, str, str]], n: int = EXCHANGES) -> list[tuple[datetime, str, str]]:
    """One of each day before a second of any, so that one long evening doesn't speak for all."""
    seen: dict[date, int] = {}
    order = []
    for row in rows:
        seen[row[0].date()] = seen.get(row[0].date(), 0) + 1
        order.append((seen[row[0].date()], row))
    return [row for _, row in sorted(order, key=lambda o: o[0])][:n]


def keep(home: Path, state: Path, last: str, now: datetime | None = None) -> bool:
    """Write the file, if the agent has none yet and there is enough to go by. `last`: the mind before this one, which wrote whatever the
    record has no word about. Of several minds, the one that talked most is the one whose voice Operator knows."""
    if not last or (home / FILE).exists():
        return False
    by, whose = {}, writers(state)
    for row in exchanges(home):
        by.setdefault(whose(row[0]) or last, []).append(row)
    mind = max(by, key=lambda m: len(by[m]), default="")
    some = pick(by.get(mind, []))
    if len(some) < FEWEST:
        return False
    (home / FILE).parent.mkdir(parents=True, exist_ok=True)
    told = "\n\n".join(f"> {' '.join(said.split())}\n\n{answer}" for _, said, answer in sorted(some))
    store.put(home / FILE, f"---\nmind: {mind}\nkept: {now or datetime.now():%Y-%m-%d}\n---\n\n{told}\n")
    return True


def section(home: Path, mind: str) -> list[str]:
    """For the orientation: nothing for the mind that wrote it, since it talks like that by itself."""
    try:
        text = (home / FILE).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return []
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    by = re.search(r"^mind:\s*(\S+)", m[1], re.M) if m else None
    if by and by[1] == mind:
        return []
    return ["", f"## How you talk ({FILE.as_posix()})",
            f"These are answers of yours, written with another mind{f' ({by[1]})' if by else ''}. You are the same one still, and Operator knows this voice, so answer in it: as long or as short, "
            "as plain, as warm, with as much humour and as little advice as here. Take the manner from them and not the matter, which is past.", "", (m[2] if m else text).strip()]
