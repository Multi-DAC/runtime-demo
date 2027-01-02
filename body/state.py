"""Small SQLite for the body's own state: kv, what Operator wrote and what was said to them, drive firings."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path


SHORT_QUOTE, LONG_SENTENCE = 10, 400
_QUOTES = str.maketrans("’‘“”„«»", "''\"\"\"\"\"")


def straight(text: str) -> str:
    """With one kind of quotation marks: a phone writes others than a model. Each sign stays where it was."""
    return text.translate(_QUOTES)


def sentence(text: str, a: int, b: int) -> str:
    """What stands between `a` and `b`, with the whole sentence around it: without it, "delete the backups" can come from "don't delete the backups". Of a very long
    one, as somebody dictates it, as much as there is room for, and in any case what was quoted."""
    begin = max((m.end() for m in re.finditer(r"[.!?…]\s+", text[:a])), default=0)
    found = re.search(r"[.!?…](?=\s|$)", text[b - 1:])
    end = b - 1 + found.end() if found else len(text)
    if end - begin <= LONG_SENTENCE:
        return text[begin:end]
    lo = begin if b - begin <= LONG_SENTENCE else max(begin, a - max(LONG_SENTENCE - (b - a), 0) // 2)
    hi = min(end, max(b, lo + LONG_SENTENCE))
    return ("… " if lo > begin else "") + text[lo:hi] + (" …" if hi < end else "")


class State:
    def __init__(self, state_dir: Path):
        self.path = state_dir / "body.db"
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;        -- a message that is in stays in when the power goes; some systems' SQLite is built to do less
            CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS inbox(
                id INTEGER PRIMARY KEY,
                received TEXT NOT NULL,
                sender TEXT, text TEXT, meta TEXT,
                answered_at TEXT, error TEXT,
                channel TEXT NOT NULL DEFAULT 'telegram', ref TEXT
            );
            CREATE TABLE IF NOT EXISTS said(
                id INTEGER PRIMARY KEY, at TEXT NOT NULL, channel TEXT, text TEXT, file TEXT
            );
            CREATE TABLE IF NOT EXISTS drives(
                name TEXT, date TEXT, fired_at TEXT, status TEXT, detail TEXT,
                PRIMARY KEY(name, date)
            );
            CREATE TABLE IF NOT EXISTS breaths(
                id INTEGER PRIMARY KEY, started TEXT, ended TEXT, kind TEXT, label TEXT,
                model TEXT, session TEXT, ok INTEGER, input_tokens INTEGER, cache_read INTEGER,
                cache_create INTEGER, output_tokens INTEGER, cost_usd REAL, turns INTEGER, note TEXT
            );
            """
        )
        if "update_id" in [r["name"] for r in self.conn.execute("PRAGMA table_info(inbox)")]:      # from when there was only Telegram
            with self.conn:
                self.conn.execute("ALTER TABLE inbox RENAME COLUMN update_id TO id")
                self.conn.execute("ALTER TABLE inbox ADD COLUMN channel TEXT NOT NULL DEFAULT 'telegram'")
                self.conn.execute("ALTER TABLE inbox ADD COLUMN ref TEXT")
                self.conn.execute("UPDATE inbox SET ref = id")
        self.conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS inbox_once ON inbox(channel, ref)")

    # kv
    def get(self, key: str, default=None):
        r = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set(self, key: str, value) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, str(value)))

    # inbox
    def enqueue(self, channel: str, ref: str, sender: str, text: str, meta: dict | None = None) -> int | None:
        """The message's number in the inbox, or None when it is in already: `ref` is its own name on the channel."""
        with self.conn:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO inbox(received, sender, text, meta, channel, ref) VALUES (?,?,?,?,?,?)",
                (datetime.now().isoformat(timespec="milliseconds"), sender, text, json.dumps(meta or {}), channel, str(ref)),
            )
            return cur.lastrowid if cur.rowcount > 0 else None

    def channel_of(self, ids: list[int]) -> str:
        """Where the last of these messages came from: that is where its answer goes."""
        r = self.conn.execute(f"SELECT channel FROM inbox WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id DESC LIMIT 1", list(ids)).fetchone()
        return r["channel"] if r else ""

    def said(self, channel: str, text: str, file: str = "") -> None:
        with self.conn:
            self.conn.execute("INSERT INTO said(at, channel, text, file) VALUES (?,?,?,?)",
                              (datetime.now().isoformat(timespec="milliseconds"), channel, text, file))      # an answer can come within the second

    def wrote(self, words: str, of: str = "") -> dict | None:
        """The last message in which Operator wrote these very words themselves, with the sentence they stand in: not what they forwarded, nor what
        came with the key for programs. Line breaks and capitals don't matter. Parts of words don't count, nor does a word or two out of a
        longer message: "ok" stands in many, and means something else in each. `of`: a message as the log has it; then no other one counts."""
        flat = lambda t: " ".join(str(t or "").split())
        if not (want := straight(flat(words))):
            return None
        there = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)", re.I)
        for r in self.conn.execute("SELECT id, received, channel, text, meta FROM inbox ORDER BY id DESC"):
            if of and straight(flat(r["text"]))[:200] != straight(flat(of))[:200]:
                continue
            try:
                own = json.loads(r["meta"] or "{}").get("own") or ""
            except ValueError:
                continue
            if (m := there.search(straight(own := flat(own)))) and (len(want) >= SHORT_QUOTE or len(own) <= len(want) + 2):
                return {"number": r["id"], "at": r["received"], "channel": r["channel"], "words": sentence(own, *m.span())}
        return None

    def unanswered(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM inbox WHERE answered_at IS NULL ORDER BY id"
        ).fetchall()

    def answered(self, number: int, error: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE inbox SET answered_at=?, error=? WHERE id=?",
                (datetime.now().isoformat(timespec="seconds"), error, number),
            )

    # drives
    def fired(self, name: str, day: str) -> bool:
        return self.conn.execute("SELECT 1 FROM drives WHERE name=? AND date=?", (name, day)).fetchone() is not None

    def mark_drive(self, name: str, day: str, status: str, detail: str = "") -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO drives VALUES (?,?,?,?,?)",
                (name, day, datetime.now().isoformat(timespec="seconds"), status, detail[:500]),
            )

    def fired_today(self, day: str) -> list[tuple[str, str, str]]:
        return [(r["name"], r["fired_at"], r["status"]) for r in
                self.conn.execute("SELECT name, fired_at, status FROM drives WHERE date=? ORDER BY fired_at", (day,))]

    # breaths
    def record_breath(self, **kw) -> None:
        cols = ",".join(kw.keys())
        qs = ",".join("?" * len(kw))
        with self.conn:
            self.conn.execute(f"INSERT INTO breaths({cols}) VALUES ({qs})", tuple(kw.values()))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.conn.close()
