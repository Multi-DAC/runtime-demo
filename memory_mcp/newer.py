"""What a log says was true of its day. A search finds it years later, and often before the memory that corrected it: the fact stood in a dozen talks, and the
correction in one.

So where an entry of a log or a summary says what a memory said that has been corrected since, the correction is shown with it. Nothing is hidden or moved, and the
entry stays as it was written. It goes by words alone: an entry that says the old thing in quite other words is not noticed.

That a changed fact comes back in old journals, and how often, was measured by Nekyia Labs for Teiresias (Apache-2.0); none of their code is used here."""
from __future__ import annotations

import re
import sqlite3
from functools import lru_cache

RECORDS = ("item", "record")
CHAIN = 12                       # corrections of corrections that are followed
ENOUGH, SPECIAL = 0.6, 0.5       # shares of the old memory's words, and of those that the new one hasn't, which an entry must have
TOLD = 0.3                       # a share of what only the new one says: an entry with so much of it knows of the change
LEAST = 2.5                      # words in common, whatever the shares say; a short one counts for half

_WORD = re.compile(r"\w+")
_CONTRACTED = re.compile(r"\b(?:(\w+)n['’]t|(ca|wo|do|is|does|did|are|was|were|has|have|had|could|would|should)nt|(can)not)\b")          # cut at the sign, can't would say can
_WHOLE = {"ca": "can", "wo": "will", "sha": "shall"}
NOT = frozenset(("not", "no", "never", "nicht", "kein", "nie", "pas", "jamai", "nunca", "non"))          # as words() cuts them
_SENTENCE = re.compile(r"(?<=[.!?…])\s+|\n+")
_BRACKETS = re.compile(r"\n\[(?:Operator's words|keywords|feeling): [^\n]*|^(?:Project [^\n]{0,90}?, \w[\w ]{0,20}|Promised to [^\n:]{0,60}|Expected(?: \(\d+% sure\))?): |\s\((?:from|by) [^()\n]*\)\s*$")


@lru_cache(maxsize=4096)
def words(text: str, most: int = 5) -> frozenset[str]:
    """Those that say something, by their beginnings: closes and closed are one, and so are fire and fired."""
    text = _CONTRACTED.sub(lambda m: f"{_WHOLE.get(w := m[1] or m[2] or m[3], w)} not", text.lower())
    return frozenset(w if any(c.isdigit() for c in w) else w[:most] for w in _WORD.findall(text) if len(w) > 2 or w in NOT or any(c.isdigit() for c in w))


def _much(some: frozenset[str]) -> float:
    """Short words are mostly those that stand in every sentence, in whichever language."""
    return sum(1.0 if len(w) > 3 or any(c.isdigit() for c in w) else 0.5 for w in some)


def _pieces(text: str, most: int) -> list[frozenset[str]]:
    """Each sentence, and each with the next: a fact is seldom said over more."""
    each = [words(s, most) for s in _SENTENCE.split(text[:4000]) if s.strip()]
    return each + [a | b for a, b in zip(each, each[1:])]


def _says(piece: frozenset[str], old: frozenset[str], new: frozenset[str]) -> bool:
    special, both, fresh = old - new, _much(piece & old), new - old
    if bool(NOT & old) != bool(NOT & new) == bool(NOT & piece):                 # the two differ by a "not", and the entry is on the new one's side
        return False
    if both < min(LEAST, _much(old)) or both < ENOUGH * _much(old) or fresh and _much(fresh & piece) >= TOLD * _much(fresh):
        return False
    return _much(special & piece) >= SPECIAL * _much(special) if special else bool(fresh)          # the new one may say all that the old one did, and "not"


def says_the_old(text: str, old: str, new: str) -> bool:
    """Whether a text says what `old` says, and not what came to stand in its place."""
    old, new = _BRACKETS.sub("", old), _BRACKETS.sub("", new)
    most = next((n for n in (5, 99) if words(old, n) != words(new, n)), 0)                  # seven and seventeen begin alike: then it goes by the whole words
    return bool(most) and any(_says(p, words(old, most), words(new, most)) for p in _pieces(text, most))


def corrections(conn: sqlite3.Connection, until: str = "") -> list[dict]:
    """Every record that another has taken the place of, with what each of the two says: {old, new, at, was, now}. `until`: as it was at that moment. One of which
    nobody knows when it was written is left out: it can't be said of any entry that it came before."""
    return [dict(r) for r in conn.execute(
        "SELECT s.old_ref old, s.new_ref new, COALESCE(s.at, n.date) at, o.text was, n.text now FROM supersessions s "
        "JOIN docs o ON o.ref = s.old_ref AND o.source IN ('item','record','store') AND o.kind NOT LIKE '%expansion' "
        "JOIN docs n ON n.ref = s.new_ref AND n.source IN ('item','record') AND n.kind NOT LIKE '%expansion' "
        "WHERE COALESCE(s.at, n.date, '') <> '' AND (? = '' OR COALESCE(s.at, n.date) <= ?)", (until, until))]


def mark(results: list[dict], conn: sqlite3.Connection, until: str = "") -> None:
    """Give each entry of a log among these that says an older thing `since`: [(the day, the record that stands now, what it says, since when that one is let go or "")]."""
    logs = [r for r in results if r["source"] not in RECORDS and r.get("date") and not r.get("superseded_by")]
    if not logs or not (pairs := corrections(conn, until)):
        return
    pairs.sort(key=lambda p: str(p["at"]))
    after = {p["old"]: p for p in pairs}
    for r in logs:
        row = conn.execute("SELECT text FROM docs WHERE id=?", (r["id"],)).fetchone()
        text, found = row["text"] if row else "", {}
        its = words(text[:4000])
        for p in pairs:
            if str(p["at"])[:10] > r["date"] and len(its & words(_BRACKETS.sub("", p["was"]))) > 1 and says_the_old(text, p["was"], p["now"]):       # of the same day: most likely the talk in which it was put right
                last, seen = p, {p["old"]}
                while last["new"] in after and last["new"] not in seen and len(seen) < CHAIN:
                    seen.add(last["new"])
                    last = after[last["new"]]
                found[last["new"]] = last
        if found:
            gone = lambda ref: conn.execute("SELECT at FROM fadings WHERE ref=? AND (? = '' OR at IS NULL OR at <= ?)", (ref, until, until)).fetchone()
            r["since"] = sorted(((str(p["at"])[:10], ref, p["now"], str(g["at"] or "some day")[:10] if (g := gone(ref)) else "") for ref, p in found.items()), reverse=True)[:2]
