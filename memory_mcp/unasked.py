"""What the memory holds that may bear on a message, found before the agent reads it.

An agent looks something up when a word makes it think that there is something to find. For "where do I put the family
photos?" none does, and the decision of last spring is passed over. So the memories that share the most with the message come
with it: by the words alone, in some milliseconds, without a model. A word counts for more the fewer entries hold it. What
comes is few, marked as a guess, and each memory comes once in a session."""
from __future__ import annotations

import math
import sqlite3

from memory_mcp import index

MOST, WORDS = 3, 12
ENOUGH = 6.0            # what a memory has to share with the message: one word that one entry in 400 holds, or two that one in 20 does
YOUNG = 200             # entries: in a memory this small it can't be told yet which words are common
CHARS = 300


def _weighed(conn: sqlite3.Connection, words: list[str], n: int) -> dict[str, float]:
    """The rarest of these words that the memory holds at all, each with its weight. The index keeps words by their stem, so it is
    asked to take the message apart itself."""
    conn.executescript("""CREATE VIRTUAL TABLE temp.said USING fts5(word, tokenize='porter unicode61');
                          CREATE VIRTUAL TABLE temp.said_stems USING fts5vocab(temp, said, instance);
                          CREATE VIRTUAL TABLE temp.all_stems USING fts5vocab(main, fts, row);""")
    conn.executemany("INSERT INTO temp.said(rowid, word) VALUES (?,?)", enumerate(words))
    held: dict[int, float] = {}
    for at, docs in conn.execute("SELECT s.doc, a.doc FROM temp.said_stems s JOIN temp.all_stems a ON a.term = s.term"):
        held[at] = max(held.get(at, 0.0), math.log((n + 1) / docs) if docs else 0.0)
    common = 1.0 if n >= YOUNG else 0.0            # more than one entry in three
    return dict(sorted(((words[at], w) for at, w in held.items() if w > common), key=lambda e: -e[1])[:WORDS])


def bearing(message: str, leave_out: list[str] = (), before: str = "", most: int = MOST) -> list[dict]:
    """The memories that share the most with `message`, best first. Not those in `leave_out`, nor those written from `before` on (the
    session knows them), corrected, faded, or come from outside: what a stranger wrote must not turn up unasked."""
    if not index.DB.exists():
        return []
    words = list(dict.fromkeys(t.strip("'’-").lower() for t in index._WORD.findall(message[:4000]) if len(t.strip("'’-")) > 1))
    conn = index.connect()
    try:
        n = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        weight = _weighed(conn, words, n) if words and n else {}
        best = conn.execute("SELECT d.ref, d.id FROM fts JOIN docs d ON d.id = fts.rowid WHERE fts MATCH ? AND d.source = 'item' "
                            "AND d.kind NOT IN ('%s', '%s') AND COALESCE(d.date, '') || 'T' || COALESCE(d.time, '') < ? ORDER BY bm25(fts) LIMIT 30"
                            % index.HIDDEN_KINDS, (" OR ".join(f'"{w}"' for w in weight), before or "9999")).fetchall() if weight else []
        shares = dict.fromkeys((r[0] for r in best), 0.0)          # in the order of the ranking
        for word, w in weight.items():
            for i in {r[0] for r in conn.execute("SELECT rowid FROM fts WHERE fts MATCH ? AND rowid IN (%s)" % ",".join("?" * len(best)),
                                                 (f'"{word}"', *(r[1] for r in best)))}:
                shares[next(r[0] for r in best if r[1] == i)] += w
        old = {r[0] for r in conn.execute("SELECT old_ref FROM supersessions")}
    finally:
        conn.close()
    out = []
    for ref, share in shares.items():
        if len(out) == most:
            break
        if n >= YOUNG and share < min(ENOUGH, 0.8 * math.log(n)) or ref in old or ref in leave_out or not (it := index.item(ref)) or it.get("outside"):
            continue
        out.append({"ref": ref, "date": str(it.get("created") or "")[:10], "text": " ".join(str(it.get("content") or "").split()), "origin": index.origin(it)})
    return out


def in_words(found: list[dict]) -> str:
    return "\n".join(["(Your memory holds this, found by the words alone. It may bear on the message, or not:",
                      *(f"- {f['date']} {f['ref']}: {f['text'][:CHARS]}{' …' if len(f['text']) > CHARS else ''}{' · ' + f['origin'] if f['origin'] else ''}" for f in found)]) + ")"
