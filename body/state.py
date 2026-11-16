"""Small SQLite for the body's own state: kv, Telegram inbox, drive firings."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path


class State:
    def __init__(self, state_dir: Path):
        self.path = state_dir / "body.db"
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS inbox(
                update_id INTEGER PRIMARY KEY,
                received TEXT NOT NULL,
                sender TEXT, text TEXT, meta TEXT,
                answered_at TEXT, error TEXT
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

    # kv
    def get(self, key: str, default=None):
        r = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set(self, key: str, value) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, str(value)))

    # inbox
    def enqueue(self, update_id: int, sender: str, text: str, meta: dict) -> bool:
        with self.conn:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO inbox(update_id, received, sender, text, meta) VALUES (?,?,?,?,?)",
                (update_id, datetime.now().isoformat(timespec="seconds"), sender, text, json.dumps(meta)),
            )
            return cur.rowcount > 0

    def unanswered(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM inbox WHERE answered_at IS NULL ORDER BY update_id"
        ).fetchall()

    def answered(self, update_id: int, error: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE inbox SET answered_at=?, error=? WHERE update_id=?",
                (datetime.now().isoformat(timespec="seconds"), error, update_id),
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
