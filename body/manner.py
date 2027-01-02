"""How the agent talks, kept in its own words, for a mind that didn't write them.

What the agent knows is in its files, and another mind that reads them knows it too. How it talks was nowhere: it came from the mind, and it went
with it (docs/BENCHMARKS.md has the figures). So when the mind changes, some of the agent's own exchanges from before go into identity/voice.md, and the
orientation shows them to any mind but the one that wrote them. The file is the agent's; what it takes out or puts in stays so.

The mind that goes knows best which those are, and what it knows and never wrote down. So it gets a last breath (Body.maybe_hand_over): it chooses
among exchanges that the body has looked out, by their numbers, so that nothing stands there that was never said, and it writes a letter to itself
with the next mind. Where it can't be asked, a rule chooses (keep), and there is no letter."""
from __future__ import annotations

import bisect
import re
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from . import store

FILE = Path("identity") / "voice.md"
LETTERS = Path("identity") / "letters"
EXCHANGES, FEWEST, OFFERED = 8, 3, 24
LETTER_DAYS = 7             # so long is a letter put before the next mind; then it is found as anything else is
DAYS_BACK = 120
AFTER, LONGEST = timedelta(minutes=1), timedelta(hours=6)       # from a breath's end to its words in the log; how long one may go on after a word
WORK = re.compile(r"```|^\s*(?:#|\||[-*+]\s|\d+[.)]\s)|https?://", re.M)      # a list, a table, code: that is how work looks, with anybody


def plain(mind: str) -> str:
    """A model's name without the day or the size that the one who answers may put behind it."""
    return re.sub(r"(\[\w+\]|[-@]\d{8})+$", "", mind)


def writers(state: Path) -> Callable[[datetime], str]:
    """Which mind wrote what stands in the log at a given moment, from the record of breaths; "" where it says nothing. One mind steps in for
    another that is capped, so the log of a month can be by several. A breath is recorded when it ends and its words come into the log right after;
    what was said in the middle of one belongs to the next that ends."""
    from .state import State
    try:
        with State(state) as db:
            rows = [(datetime.fromisoformat(r["ended"]), plain(r["model"])) for r in db.conn.execute("SELECT ended, model FROM breaths WHERE model > '' AND ended > '' ORDER BY ended")]
    except (sqlite3.Error, ValueError):
        rows = []
    ends = [r[0] for r in rows]

    def at(t: datetime) -> str:
        n = bisect.bisect_right(ends, t)
        if n and t - ends[n - 1] < AFTER:
            return rows[n - 1][1]
        return rows[n][1] if n < len(rows) and ends[n] - t < LONGEST else ""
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


def _write(home: Path, mind: str, rows: list[tuple[datetime, str, str]], now: datetime) -> None:
    (home / FILE).parent.mkdir(parents=True, exist_ok=True)
    told = "\n\n".join(f"> {' '.join(said.split())}\n\n{answer}" for _, said, answer in sorted(rows))
    store.put(home / FILE, f"---\nmind: {mind}\nkept: {now:%Y-%m-%d}\n---\n\n{told}\n")


def keep(home: Path, state: Path, last: str, now: datetime | None = None) -> bool:
    """Write the file, if the agent has none yet and there is enough to go by. `last`: the mind before this one, which wrote whatever the
    record has no word about. Of several minds, the one that talked most is the one whose voice Operator knows."""
    if not last or (home / FILE).exists():
        return False
    by, whose = {}, writers(state)
    for row in exchanges(home):
        by.setdefault(whose(row[0]) or plain(last), []).append(row)
    mind = max(by, key=lambda m: len(by[m]), default="")
    some = pick(by.get(mind, []))
    if len(some) < FEWEST:
        return False
    _write(home, mind, some, now or datetime.now())
    return True


# ------------------------------------------------------------------ the last breath of the mind that goes
CHANGE = ("It is {now}, and another mind has been chosen for you: {new} takes over from the next breath on, and this is the last one with {old}. Your files, your memory, "
          "your promises and your rules stay as they are. Two things don't go along by themselves: how you talk, and what you know of this life and never wrote down. "
          "This breath is for those.")
HANDOFF = ("First overwrite memory/handoff.md for the you that carries on: where things stand, what you were in the middle of and the next step, what is owed. Under 3,000 characters.")
LETTER = ("LETTER:\nA letter to yourself with the next mind, under 2,000 characters. What would it not find in your files, or read wrongly there? What matters to Operator that was never "
          "said as a rule? How do the two of you get on? Write what is so, say where you aren't sure, and leave out what stands in your files anyway.")


def offered(home: Path, state: Path, old: str) -> list[tuple[datetime, str, str]]:
    """What the mind that goes may choose from: its own, spread over the days, the oldest first."""
    whose = writers(state)
    return sorted(pick([r for r in exchanges(home) if (whose(r[0]) or plain(old)) == plain(old)], OFFERED))


def ask(home: Path, rows: list[tuple[datetime, str, str]], old: str, new: str, now: datetime, handoff: bool) -> str:
    kept = f", or the words `as it is` if {FILE.as_posix()}, which the next mind is shown, still sounds like you" if (home / FILE).exists() else ""
    form = ([f"KEEP: the numbers of up to {EXCHANGES} of the exchanges below that sound most like you{kept}"] if rows else []) + [LETTER]
    return "\n\n".join([CHANGE.format(now=f"{now:%A %H:%M}", new=new, old=old), *([HANDOFF] if handoff else []),
                        f"{'Then answer' if handoff else 'Answer'} in this form, with nothing around it. The body reads it and keeps it in {FILE.parent.as_posix()}/, where Operator can read it too.",
                        "\n".join(form), *(["# Exchanges from your log"] if rows else []),
                        *(f"[{n}] > {' '.join(said.split())}\n\n{answer}" for n, (_, said, answer) in enumerate(rows, 1))])


def took(home: Path, said: str, rows: list[tuple[datetime, str, str]], old: str, new: str, now: datetime) -> list[Path]:
    """Keep what it answered. Returns the files that were written, as they are named in the home; what the answer lacks is not made up for."""
    wrote = []
    m = re.search(r"^[\W_]*KEEP[*_]*:(.*)$", said, re.M)
    chosen = [n for n in dict.fromkeys(map(int, re.findall(r"\d+", m[1]))) if 0 < n <= len(rows)][:EXCHANGES] if m else []
    if chosen:
        _write(home, plain(old), [rows[n - 1] for n in chosen], now)
        wrote.append(FILE)
    m = re.search(r"^[\W_]*LETTER[*_]*:[*_]*(.*)", said, re.M | re.S)
    if m and len(letter := m[1].strip().removesuffix("```").strip()) >= 40:
        f = LETTERS / f"{now:%Y-%m-%d-%H%M}-{re.sub(r'[^A-Za-z0-9.]+', '-', plain(old)).strip('-.')}.md"
        (home / f).parent.mkdir(parents=True, exist_ok=True)
        store.put(home / f, f"---\nfrom: {plain(old)}\nto: {new}\nwritten: {now:%Y-%m-%d}\n---\n\n{letter}\n")
        wrote.append(f)
    return wrote


# ------------------------------------------------------------------ what the next one gets to see
def _read(f: Path) -> tuple[dict[str, str], str]:
    """(what stands on top, the rest)."""
    try:
        text = f.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return {}, ""
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    return (dict(re.findall(r"^(\w+):\s*(\S+)", m[1], re.M)), m[2].strip()) if m else ({}, text)


def newest_letter(home: Path, now: datetime) -> tuple[Path, dict[str, str], str] | None:
    """The last one, as long as it is put before the mind that it was written to."""
    for f in sorted((home / LETTERS).glob("????-??-??-*.md"), reverse=True)[:1]:
        top, text = _read(f)
        try:
            if text and now - datetime.fromisoformat(top["written"]) < timedelta(days=LETTER_DAYS):
                return f.relative_to(home), top, text
        except (KeyError, ValueError):
            pass
    return None


def section(home: Path, mind: str, now: datetime | None = None) -> list[str]:
    """For the orientation: nothing for the mind that wrote it, since it talks like that by itself and knows what it wrote."""
    lines = []
    if (last := newest_letter(home, now or datetime.now())) and last[1].get("from") != plain(mind):
        f, top, text = last
        lines += ["", f"## A letter from you ({f.as_posix()})", f"You wrote it on {top['written']}, in your last breath with another mind ({top.get('from', '?')}), for this one. "
                  "You are shown it in the first week.", "", text]
    top, text = _read(home / FILE)
    by = top.get("mind", "")
    if not text or by and plain(by) == plain(mind):
        return lines
    return [*lines, "", f"## How you talk ({FILE.as_posix()})",
            f"These are answers of yours, written with another mind{f' ({by})' if by else ''}. You are the same one still, and Operator knows this voice, so answer in it: as long or as short, "
            "as plain, as warm, with as much humour and as little advice as here. Take the manner from them and not the matter, which is past.", "", text]
