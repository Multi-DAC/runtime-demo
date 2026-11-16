"""Agent's memory index: SQLite FTS5 built from the files in AGENT_HOME.

Files are canonical. This index is derived and disposable: delete it and rebuild.

Sources (all under AGENT_HOME):
  memory/store_export/memory.jsonl     the old body's memory store, text export
  memory/items/*.json                  memory items (old and new)
  memory/YYYY-MM-DD.md                 daily logs, split into timestamped entries
  memory/telegram/*.json + memory/telegram-history.json   chat history
  identity/, palace/, memory/handoff.md, memory/archive/, memory/daily-summaries/,
  memory/weekly-summaries/, memory/reflections/, work/, correspondence/   markdown, chunked

Usage:
  python index.py build          rebuild everything
  python index.py search "..."   quick query from the shell
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

HOME = Path(os.environ.get("AGENT_HOME", r"C:\Users\user\agent"))
REPOS = Path(os.environ.get("AGENT_REPOS", r"C:\Users\user\agent-repos"))
DB = HOME / "index" / "memory.db"
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "build", "dist"}
DOC_MAX_BYTES = 2_000_000   # a markdown file bigger than this is a generated register, not prose
EPOCH = date(2026, 1, 31)  # Day-N convention: days since the epoch

ENTRY_RE = re.compile(r"^\*\*(\d{2}:\d{2}:\d{2})\*\*\s+\S+\s+(.*)$")
DATE_IN_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})")
ENTRY_MAX = 2000
CHUNK_MAX = 2500
CHUNK_MIN = 200

DOC_ROOTS = [
    ("identity", HOME / "identity"),
    ("palace", HOME / "palace"),
    ("self", HOME / "self"),
    ("research", HOME / "Research"),
    ("projects", HOME / "projects"),
    ("corpora", HOME / "corpora"),
    ("tools", HOME / "tools"),
    ("handoff", HOME / "memory" / "handoff.md"),
    ("roadmap", HOME / "memory" / "body-roadmap.md"),
    ("battery", HOME / "memory" / "recall-battery"),
    ("archive", HOME / "memory" / "archive"),
    ("summary", HOME / "memory" / "daily-summaries"),
    ("summary", HOME / "memory" / "weekly-summaries"),
    ("reflection", HOME / "memory" / "reflections"),
    ("dream", HOME / "memory" / "dreams"),
    ("lesson", HOME / "memory" / "auto-memory"),     # mirror of Claude Code's memory for Agent's sessions
    ("work", HOME / "work"),
    ("letters", HOME / "correspondence"),
]


def day_number(d: date) -> int:
    return (d - EPOCH).days


def _h(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8", "replace")).hexdigest()


def connect(path: Path = DB) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS docs(
            id INTEGER PRIMARY KEY,
            source TEXT NOT NULL,
            ref TEXT NOT NULL,
            date TEXT,
            time TEXT,
            kind TEXT,
            text TEXT NOT NULL,
            hash TEXT UNIQUE
        );
        CREATE INDEX IF NOT EXISTS docs_date ON docs(date, time);
        CREATE INDEX IF NOT EXISTS docs_source ON docs(source, date);
        CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
            text, kind, content='docs', content_rowid='id',
            tokenize='porter unicode61'
        );
        CREATE TABLE IF NOT EXISTS days(
            date TEXT PRIMARY KEY,
            n_daily INTEGER, n_telegram INTEGER,
            first_time TEXT, last_time TEXT,
            summary TEXT
        );
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS supersessions(
            new_ref TEXT NOT NULL, old_ref TEXT NOT NULL, at TEXT,
            PRIMARY KEY(new_ref, old_ref)
        );
        """
    )


def _insert(conn, source, ref, d, t, kind, text) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    h = _h(source, d or "", t or "", kind or "", text)
    cur = conn.execute(
        "INSERT OR IGNORE INTO docs(source, ref, date, time, kind, text, hash) VALUES (?,?,?,?,?,?,?)",
        (source, ref, d, t, kind, text, h),
    )
    if cur.rowcount == 0:
        return False
    conn.execute("INSERT INTO fts(rowid, text, kind) VALUES (?,?,?)", (cur.lastrowid, text, kind or ""))
    return True


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- sources

def ingest_store(conn) -> int:
    path = HOME / "memory" / "store_export" / "memory.jsonl"
    if not path.exists():
        return 0
    n = 0
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            d = (row.get("valid_from") or "")[:10] or None
            t = (row.get("valid_from") or "")[11:19] or None
            n += _insert(conn, "store", str(row.get("memory_id")), d, t,
                         row.get("partition") or "memory", row.get("content"))
    return n


def ingest_items(conn) -> int:
    n = 0
    for p in sorted((HOME / "memory" / "items").glob("*.json")):
        try:
            row = json.loads(_read(p))
        except json.JSONDecodeError:
            continue
        created = row.get("created") or ""
        kw = row.get("keywords") or []
        text = row.get("content") or ""
        if kw:
            text = f"{text}\n[keywords: {', '.join(map(str, kw))}]"
        if row.get("feeling"):
            text = f"{text}\n[feeling: {row['feeling']}]"
        item_id = row.get("id") or p.stem
        kind = "faded" if row.get("faded") else (row.get("type") or "item")
        n += _insert(conn, "item", item_id, created[:10] or None, created[11:19] or None, kind, text)
        for old in row.get("supersedes") or []:
            conn.execute("INSERT OR IGNORE INTO supersessions(new_ref, old_ref, at) VALUES (?,?,?)",
                         (item_id, str(old), created[:10] or None))
    return n


def _split_long(text: str, cap: int) -> list[str]:
    if len(text) <= cap:
        return [text]
    out, buf = [], ""
    for para in re.split(r"\n\s*\n", text):
        if len(buf) + len(para) + 2 > cap and buf:
            out.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}" if buf else para
        while len(buf) > cap:
            out.append(buf[:cap])
            buf = buf[cap:]
    if buf:
        out.append(buf)
    return out


def _speaker(rest: str) -> str:
    head = rest.split(":", 1)[0].strip()
    if len(head) <= 48:
        return head.lstrip("→ ").strip() or "entry"
    return "entry"


def _parse_entries(text: str) -> list[tuple[str, str, str]]:
    """Split a daily-log-format file into (time, speaker, text) entries."""
    entries: list[tuple[str, str, str]] = []
    cur_t, cur_kind, buf = None, None, []
    for line in text.splitlines():
        m = ENTRY_RE.match(line)
        if m:
            if cur_t is not None:
                entries.append((cur_t, cur_kind, "\n".join(buf)))
            cur_t, rest = m.group(1), m.group(2)
            cur_kind, buf = _speaker(rest), [rest]
        else:
            buf.append(line)   # continuation, or preamble before the first stamp
    if cur_t is not None:
        entries.append((cur_t, cur_kind, "\n".join(buf)))
    elif buf:
        entries.append(("00:00:00", "log", "\n".join(buf)))
    return entries


def _ingest_entry_files(conn, files, source: str, rel_prefix: str) -> int:
    n = 0
    for p in files:
        d = p.stem
        for i, (t, kind, text) in enumerate(_parse_entries(_read(p))):
            if text.startswith("CLAUDE CODE SESSION END"):
                continue
            for j, piece in enumerate(_split_long(text.strip(), ENTRY_MAX)):
                ref = f"{rel_prefix}/{p.name}#{i}" + (f".{j}" if j else "")
                n += _insert(conn, source, ref, d, t, kind, piece)
    return n


def ingest_daily(conn) -> int:
    return _ingest_entry_files(conn, sorted((HOME / "memory").glob("????-??-??.md")), "daily", "memory")


def ingest_sessions(conn) -> int:
    """memory/sessions/YYYY-MM-DD.md: what Agent thought and did inside breaths (see sessions.py)."""
    return _ingest_entry_files(conn, sorted((HOME / "memory" / "sessions").glob("????-??-??.md")), "session", "memory/sessions")


def ingest_voice(conn) -> int:
    """memory/telegram/voice-transcripts.jsonl: {file, date, time, text} per transcribed voice note."""
    path = HOME / "memory" / "telegram" / "voice-transcripts.jsonl"
    if not path.exists():
        return 0
    n = 0
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("text"):
                n += _insert(conn, "telegram", f"voice:{row.get('file')}", row.get("date"), row.get("time"),
                             "voice note", row["text"])
    return n


def _tg_text(t) -> str:
    if isinstance(t, str):
        return t
    if isinstance(t, list):
        return "".join(x if isinstance(x, str) else str(x.get("text", "")) for x in t)
    return ""


def _tg_messages(obj):
    if isinstance(obj, dict) and "chats" in obj:  # Telethon-style export
        for chat in obj["chats"].get("list", []):
            for m in chat.get("messages", []):
                yield m
    elif isinstance(obj, dict) and "messages" in obj:  # Telegram Desktop export
        for m in obj["messages"]:
            yield m
    elif isinstance(obj, list):
        for m in obj:
            yield m


def ingest_telegram(conn) -> int:
    n = 0
    paths = [HOME / "memory" / "telegram-history.json"]
    paths += sorted((HOME / "memory" / "telegram").glob("*.json"))
    for p in paths:
        if not p.exists():
            continue
        try:
            obj = json.loads(_read(p))
        except json.JSONDecodeError:
            continue
        for m in _tg_messages(obj):
            if m.get("type") not in (None, "message"):
                continue
            text = _tg_text(m.get("text")).strip()
            if not text:
                continue   # media without words: voice notes arrive via their transcripts, not as placeholders
            when = str(m.get("date") or "")
            d, t = when[:10], when[11:19]
            who = m.get("from") or m.get("actor") or "?"
            # dedupe across overlapping exports on (date, time, speaker, text)
            n += _insert(conn, "telegram", f"tg:{m.get('id')}", d, t, who, text)
    return n


def _chunks_md(text: str) -> list[str]:
    parts, buf = [], ""
    for line in text.splitlines():
        if line.startswith("#") and len(buf) >= CHUNK_MIN:
            parts.append(buf)
            buf = line
        else:
            buf = f"{buf}\n{line}" if buf else line
    if buf:
        parts.append(buf)
    out = []
    for part in parts:
        out.extend(_split_long(part.strip(), CHUNK_MAX))
    return [c for c in out if c.strip()]


def _doc_date(p: Path) -> str:
    m = DATE_IN_NAME.search(p.name) or DATE_IN_NAME.search(str(p.parent))
    if m:
        return m.group(1)
    return datetime.fromtimestamp(p.stat().st_mtime).date().isoformat()


def _doc_roots() -> list[tuple[str, Path, Path, str]]:
    """(kind, root, base for relative refs, source) for the self tree and each repository."""
    roots = [(kind, root, HOME, "doc") for kind, root in DOC_ROOTS]
    if REPOS.exists():
        for repo in sorted(p for p in REPOS.iterdir() if p.is_dir() and not p.name.startswith(".")):
            roots.append((f"repo:{repo.name}", repo, REPOS, "repo"))
    return roots


def ingest_docs(conn) -> int:
    n = 0
    for kind, root, base, source in _doc_roots():
        files = [root] if root.is_file() else sorted(root.rglob("*.md")) if root.exists() else []
        for p in files:
            parts = p.relative_to(base).parts
            if any(s.startswith(".") or s in SKIP_DIRS for s in parts[:-1]):
                continue
            try:
                if p.stat().st_size > DOC_MAX_BYTES:
                    continue
            except OSError:
                continue
            d = _doc_date(p)
            rel = p.relative_to(base).as_posix()
            for i, chunk in enumerate(_chunks_md(_read(p))):
                n += _insert(conn, source, f"{rel}#{i}", d, None, kind, chunk)
    return n


def build_days(conn) -> int:
    conn.execute("DELETE FROM days")
    rows = conn.execute(
        """
        SELECT date,
               SUM(source='daily') AS n_daily,
               SUM(source='telegram') AS n_tg,
               MIN(time) AS t0, MAX(time) AS t1
        FROM docs WHERE date IS NOT NULL AND source IN ('daily','telegram')
        GROUP BY date
        """
    ).fetchall()
    for r in rows:
        summary = None
        sdir = HOME / "memory" / "daily-summaries"
        sp = next((p for p in (sdir / f"{r['date']}-summary.md", sdir / f"{r['date']}.md") if p.exists()), None)
        if sp:
            body = re.sub(r"^#.*\n", "", _read(sp), count=1).strip()
            summary = re.sub(r"\s+", " ", body)[:400]
        else:
            first = conn.execute(
                "SELECT text FROM docs WHERE date=? AND source IN ('telegram','daily') "
                "AND kind='Operator' ORDER BY time LIMIT 1", (r["date"],)
            ).fetchone()
            if first:
                text = re.sub(r"^\s*Operator\s*:\s*", "", first["text"])
                summary = "Operator: " + re.sub(r"\s+", " ", text)[:200]
        conn.execute(
            "INSERT INTO days(date, n_daily, n_telegram, first_time, last_time, summary) VALUES (?,?,?,?,?,?)",
            (r["date"], r["n_daily"], r["n_tg"], r["t0"], r["t1"], summary),
        )
    return len(rows)


def build(full: bool = True) -> dict:
    t0 = time.time()
    if full and DB.exists():
        for suffix in ("", "-wal", "-shm"):
            try:
                Path(str(DB) + suffix).unlink()
            except FileNotFoundError:
                pass
    conn = connect()
    _schema(conn)
    counts = {}
    with conn:
        counts["store"] = ingest_store(conn)
        counts["items"] = ingest_items(conn)
        counts["daily"] = ingest_daily(conn)
        counts["sessions"] = ingest_sessions(conn)
        counts["telegram"] = ingest_telegram(conn)
        counts["voice"] = ingest_voice(conn)
        counts["docs"] = ingest_docs(conn)
        counts["days"] = build_days(conn)
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('built_at', ?)", (datetime.now().isoformat(timespec="seconds"),))
    conn.execute("INSERT INTO fts(fts) VALUES ('optimize')")
    conn.commit()
    counts["total_docs"] = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    counts["seconds"] = round(time.time() - t0, 1)
    conn.close()
    return counts


# ---------------------------------------------------------------- queries

_WORD = re.compile(r"[\w'’-]+", re.UNICODE)


def _match_expr(query: str, mode: str) -> str:
    terms = [t.strip("'’-") for t in _WORD.findall(query)]
    terms = [t for t in terms if t and not t.isdigit() or len(t) > 3]
    if not terms:
        return ""
    quoted = ['"' + t.replace('"', '') + '"' for t in terms]
    return (" AND " if mode == "and" else " OR ").join(quoted)


FUSE_N = 100   # each side's top N enters the fusion
RRF_K = 60


def _embed():
    try:
        from memory_mcp import embed
    except ImportError:            # index.py run as a script from memory_mcp/
        import embed
    return embed


def search(query: str, k: int = 10, since: str | None = None, until: str | None = None,
           sources: list[str] | None = None, as_of: str | None = None, include_faded: bool = False,
           conn: sqlite3.Connection | None = None, mode: str = "hybrid") -> list[dict]:
    """Hybrid search: the lexical (FTS5) and dense (embedding) rankings, each side's top FUSE_N fused by
    reciprocal rank (k=RRF_K). `mode="lexical"` is the FTS5 side alone; so is hybrid whenever the vectors are
    absent or fail to load. `as_of` answers 'what did I believe on that day': only entries dated on or
    before it, and supersession links made after it are ignored. Without `as_of`, superseded items
    are still returned but carry `superseded_by` so a correction is visible, never silently hidden.
    Faded items (forget) are left out unless `include_faded`."""
    own = conn is None
    conn = conn or connect()
    try:
        filt = dict(since=since, until=until, sources=sources, as_of=as_of, include_faded=include_faded)
        dense = None
        if mode == "hybrid":
            emb = _embed()
            dense = emb.get(DB.parent, emb.built_at(conn))
        if dense is None:
            results = _lexical(query, k, conn=conn, **filt)
        else:
            results = _fuse(query, k, dense, conn, filt)
        _mark_superseded(results, conn, as_of)
        return results
    finally:
        if own:
            conn.close()


def _filter_sql(since, until, sources, as_of, include_faded) -> tuple[str, list]:
    sql, params = "", []
    if not include_faded:
        sql += " AND d.kind != 'faded'"
    if since:
        sql += " AND d.date >= ?"; params.append(since)
    if until:
        sql += " AND d.date <= ?"; params.append(until)
    if as_of:
        sql += " AND (d.date IS NULL OR d.date <= ?)"; params.append(as_of)
    if sources:
        sql += " AND d.source IN (%s)" % ",".join("?" * len(sources)); params += sources
    return sql, params


def _fuse(query: str, k: int, dense, conn, filt: dict) -> list[dict]:
    lex = _lexical(query, max(k, FUSE_N), conn=conn, **filt)[:FUSE_N]
    allowed = None
    if any(filt[f] for f in ("since", "until", "sources", "as_of")):
        where, params = _filter_sql(**filt)
        allowed = {r[0] for r in conn.execute("SELECT d.id FROM docs d WHERE 1=1" + where, params)}
    try:
        q = dense.encode(query)
        den = dense.rank(q, FUSE_N, allowed=allowed)
        if not filt["include_faded"] and allowed is None:
            # faded docs are few and `kind` has no index, so look them up among the candidates by primary key and
            # rank again without them until none are left: exact, and the list is never short
            exclude: set[int] = set()
            while faded := _faded_among(conn, den):
                exclude |= faded
                den = dense.rank(q, FUSE_N, exclude=exclude)
    except Exception as e:  # noqa: BLE001
        print(f"index: dense ranking failed, lexical only: {e!r}", file=sys.stderr)
        return lex[:k]
    score: dict[int, float] = {}
    for ranked in ([r["id"] for r in lex], den):
        for n, i in enumerate(ranked):
            score[i] = score.get(i, 0.0) + 1.0 / (RRF_K + n + 1)
    top = sorted(score, key=lambda i: -score[i])[:k]
    by_id = {r["id"]: r for r in lex}
    missing = [i for i in top if i not in by_id]
    if missing:
        for r in conn.execute("SELECT id, source, ref, date, time, kind, text FROM docs WHERE id IN (%s)"
                              % ",".join("?" * len(missing)), missing):
            d = dict(r)
            text = " ".join(d.pop("text").split())
            d["snip"] = text[:220] + (" …" if len(text) > 220 else "")
            by_id[d["id"]] = d
    out = []
    for i in top:
        r = dict(by_id[i])
        r["score"] = -score[i]                     # lower is better, as with bm25
        out.append(r)
    return out


def _faded_among(conn, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    return {r[0] for r in conn.execute("SELECT id FROM docs WHERE kind = 'faded' AND id IN (%s)"
                                       % ",".join("?" * len(ids)), ids)}


def _mark_superseded(results: list[dict], conn, as_of) -> None:
    for r in results:
        if r["source"] != "item":
            continue
        q = "SELECT new_ref, at FROM supersessions WHERE old_ref=?"
        p: list = [r["ref"]]
        if as_of:
            q += " AND (at IS NULL OR at <= ?)"; p.append(as_of)
        sup = conn.execute(q + " ORDER BY at DESC LIMIT 1", p).fetchone()
        if sup:
            r["superseded_by"] = sup["new_ref"]
            r["superseded_at"] = sup["at"]


def _lexical(query: str, k: int, since: str | None = None, until: str | None = None,
             sources: list[str] | None = None, as_of: str | None = None, include_faded: bool = False,
             conn: sqlite3.Connection | None = None) -> list[dict]:
    """FTS5 search: every term (AND) first, any term (OR) if that finds fewer than min(k, 3)."""
    own = conn is None
    conn = conn or connect()
    try:
        results: list[dict] = []
        for mode in ("and", "or"):
            expr = _match_expr(query, mode)
            if not expr:
                break
            sql = ("SELECT d.id, d.source, d.ref, d.date, d.time, d.kind, "
                   "snippet(fts, 0, '[', ']', ' … ', 28) AS snip, bm25(fts) AS score "
                   "FROM fts JOIN docs d ON d.id = fts.rowid WHERE fts MATCH ?")
            where, params = _filter_sql(since, until, sources, as_of, include_faded)
            sql += where + " ORDER BY score LIMIT ?"
            params = [expr] + params + [k]
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                rows = []
            results = [dict(r) for r in rows]
            if len(results) >= min(k, 3):
                break
        return results
    finally:
        if own:
            conn.close()


def recall_day(d: str, max_chars: int = 12000, conn: sqlite3.Connection | None = None) -> str:
    own = conn is None
    conn = conn or connect()
    try:
        rows = conn.execute(
            "SELECT time, source, kind, text FROM docs WHERE date=? AND source IN ('daily','telegram','session') "
            "AND NOT (source='session' AND kind IN ('tool','Agent (thinking)')) ORDER BY time, id", (d,)
        ).fetchall()
        if not rows:
            return f"No entries for {d}."
        try:
            dn = day_number(date.fromisoformat(d))
            head = f"{d} (Day {dn}, {date.fromisoformat(d).strftime('%A')}) — {len(rows)} entries\n"
        except ValueError:
            head = f"{d} — {len(rows)} entries\n"
        out, used, shown = [head], len(head), 0
        for r in rows:
            text = re.sub(r"\s+", " ", r["text"])[:600]
            tag = {"telegram": "tg", "session": "inside"}.get(r["source"], "log")
            line = f"{r['time'] or '--:--:--'} [{tag}] {r['kind']}: {text}\n"
            if used + len(line) > max_chars:
                break
            out.append(line); used += len(line); shown += 1
        if shown < len(rows):
            out.append(f"(truncated: {len(rows) - shown} more entries; read memory/{d}.md for the full day)")
        return "".join(out)
    finally:
        if own:
            conn.close()


def _rollups(kind: str, start: date, end: date) -> list[tuple[str, str]]:
    """(label, first 300 chars) for weekly (YYYY-Www.md) or monthly (YYYY-MM.md) summaries in range."""
    folder = HOME / "memory" / ("weekly-summaries" if kind == "week" else "monthly-summaries")
    out = []
    for p in sorted(folder.glob("*.md")) if folder.exists() else []:
        m = re.match(r"(\d{4})-W(\d{2})", p.stem) if kind == "week" else re.match(r"(\d{4})-(\d{2})$", p.stem)
        if not m:
            continue
        try:
            when = (date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1) if kind == "week"
                    else date(int(m.group(1)), int(m.group(2)), 1))
        except ValueError:
            continue
        if start <= when <= end:
            body = re.sub(r"^#.*\n", "", _read(p), count=1).strip()
            out.append((p.stem, re.sub(r"\s+", " ", body)[:300]))
    return out


def timeline(start: str, end: str | None = None, max_days: int = 60,
             conn: sqlite3.Connection | None = None) -> str:
    own = conn is None
    conn = conn or connect()
    try:
        end = end or date.today().isoformat()
        try:
            span = (date.fromisoformat(end) - date.fromisoformat(start)).days
        except ValueError:
            span = 0
        if span > 45:   # long range: rollups if there are any, else the newest days
            kind = "month" if span > 200 else "week"
            rolls = _rollups(kind, date.fromisoformat(start), date.fromisoformat(end))
            if rolls:
                head = f"{len(rolls)} {kind}ly summaries for {start} → {end} (ask a narrower range for days):\n"
                return head + "\n".join(f"{label} · {text}" for label, text in rolls)
        rows = conn.execute(
            "SELECT * FROM days WHERE date BETWEEN ? AND ? ORDER BY date DESC LIMIT ?",
            (start, end, max_days),
        ).fetchall()
        if not rows:
            return f"No days recorded between {start} and {end}."
        lines = []
        for r in reversed(rows):
            try:
                dd = date.fromisoformat(r["date"])
                stamp = f"{r['date']} {dd.strftime('%a')} D{day_number(dd)}"
            except ValueError:
                stamp = r["date"]
            lines.append(f"{stamp} · {r['n_daily'] or 0} log / {r['n_telegram'] or 0} tg · {r['summary'] or '(no summary)'}")
        return "\n".join(lines)
    finally:
        if own:
            conn.close()


def remember(text: str, kind: str = "note", keywords: list[str] | None = None,
             supersedes: list[str] | None = None, feeling: str = "") -> str:
    """Append a memory item file (old-body-compatible shape) and index it. `supersedes` names earlier
    item ids this one corrects or replaces; they stay retrievable, labelled. `feeling` is how it
    felt, in Agent's words, indexed so it can be searched for."""
    now = datetime.now()
    item_id = "itm_" + hashlib.sha1(f"{now.isoformat()}{text}".encode()).hexdigest()[:6]
    row = {
        "id": item_id,
        "type": kind,
        "content": text,
        "source": "agent (remember)",
        "categories": [kind],
        "related_items": [],
        "links": list(supersedes or []),
        "supersedes": list(supersedes or []),
        "keywords": keywords or [],
        "feeling": feeling.strip() or None,
        "importance": 5,
        "created": now.isoformat(),
        "last_accessed": now.isoformat(),
    }
    p = HOME / "memory" / "items" / f"{item_id}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    conn = connect()
    try:
        _schema(conn)
        with conn:
            body = text + (f"\n[keywords: {', '.join(keywords)}]" if keywords else "")
            if feeling.strip():
                body += f"\n[feeling: {feeling.strip()}]"
            _insert(conn, "item", item_id, now.date().isoformat(), now.strftime("%H:%M:%S"), kind, body)
            for old in supersedes or []:
                conn.execute("INSERT OR IGNORE INTO supersessions(new_ref, old_ref, at) VALUES (?,?,?)",
                             (item_id, old, now.date().isoformat()))
    finally:
        conn.close()
    return item_id


def forget(item_id: str, reason: str = "") -> bool:
    """Let a memory fade: the file stays, marked, and default search no longer returns it."""
    p = HOME / "memory" / "items" / f"{item_id}.json"
    if not p.exists():
        return False
    row = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    row["faded"] = True
    row["faded_at"] = datetime.now().isoformat(timespec="minutes")
    row["faded_reason"] = reason.strip()[:300]
    p.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    conn = connect()
    try:
        with conn:
            conn.execute("UPDATE docs SET kind='faded' WHERE source='item' AND ref=?", (item_id,))
    finally:
        conn.close()
    return True


def resurface(today: date | None = None, conn: sqlite3.Connection | None = None) -> list[dict]:
    """One memory each from a year, a month, and a week ago (those that exist), chosen by date.
    Deterministic per day, so a morning's resurfacing is the same if the orientation is composed twice."""
    today = today or date.today()
    own = conn is None
    conn = conn or connect()
    out = []
    try:
        for label, delta in (("a year ago", 365), ("a month ago", 30), ("a week ago", 7)):
            d = (today - timedelta(days=delta)).isoformat()
            seed = day_number(today) * 7919
            row = conn.execute(
                "SELECT id, source, ref, date, kind, text FROM docs WHERE date=? AND source IN ('item','store','daily','telegram') "
                "AND kind NOT IN ('faded','CC prompt','tool','body','log') AND length(text) BETWEEN 80 AND 1500 "
                "ORDER BY (id * 2654435761 + ?) % 1000003 LIMIT 1", (d, seed)).fetchone()
            if row:
                out.append({"when": label, "date": d, "source": row["source"], "kind": row["kind"], "ref": row["ref"],
                            "text": re.sub(r"\s+", " ", row["text"])[:320]})
        return out
    finally:
        if own:
            conn.close()


def stats() -> dict:
    if not DB.exists():
        return {"built": False}
    conn = connect()
    try:
        out = {"built": True}
        for r in conn.execute("SELECT source, COUNT(*) c FROM docs GROUP BY source"):
            out[r["source"]] = r["c"]
        out["days"] = conn.execute("SELECT COUNT(*) FROM days").fetchone()[0]
        last = conn.execute("SELECT MAX(date) FROM days").fetchone()[0]
        out["last_day"] = last
        m = conn.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()
        out["built_at"] = m[0] if m else None
        return out
    finally:
        conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "build":
        print(json.dumps(build(), indent=2), flush=True)
        try:                    # the vectors are extra: if they fail, the lexical index above still stands
            c = connect()
            try:
                print(json.dumps({"dense": _embed().refresh(c, DB.parent)}), flush=True)
            finally:
                c.close()
        except Exception as e:  # noqa: BLE001
            print(f"dense refresh FAILED, search stays lexical: {e!r}", flush=True)
    elif cmd == "stats":
        print(json.dumps(stats(), indent=2))
    elif cmd == "search":
        for r in search(" ".join(sys.argv[2:]), k=10):
            print(f"{r['date']} {r['time'] or ''} [{r['source']}/{r['kind']}] {r['ref']}\n    {r['snip']}\n")
    elif cmd == "day":
        print(recall_day(sys.argv[2]))
    elif cmd == "timeline":
        print(timeline(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None))
    else:
        print(__doc__)
