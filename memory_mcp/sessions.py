"""Session digests: what Agent thought and did inside each breath, distilled from the CLI's own transcripts into
memory/sessions/YYYY-MM-DD.md in the daily-log format. The raw transcript stays where the CLI keeps it; the digest is
the part that belongs to memory (committed, indexed, searchable).

    python sessions.py [YYYY-MM-DD]     digest one day (default: today)
    python sessions.py all              digest every day that has transcripts
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from body import daylog, engines, habits, paths  # noqa: E402

HOME = paths.home()
TEXT_CAP = 2000
THINK_CAP = 4000


def transcripts(home: Path = HOME) -> list[tuple[type, Path]]:
    """(the engine that wrote it, the file) for every transcript of this home: the folder of each engine that keeps
    them by folder, and those hooks/session_start.py wrote down. All engines, not just the one in use, so a change of
    engine loses nothing."""
    out = []
    for name in engines.NAMES:
        d = engines.find(name).transcript_dir(home)
        if d and d.is_dir():
            out += [(engines.find(name), f) for f in sorted(d.glob("*.jsonl"))]
    try:
        noted = (paths.state() / "transcripts.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        noted = []
    for ln in noted:
        try:
            row = json.loads(ln)
            f = Path(row["path"])
            if f.is_file():
                out.append((engines.find(row["engine"]), f))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def entries_for_day(day: date, found: list[tuple[type, Path]] | None = None) -> list[tuple[datetime, str, str]]:
    out: list[tuple[datetime, str, str]] = []
    day_start = datetime.combine(day, datetime.min.time()).astimezone()
    for engine, f in transcripts() if found is None else found:
        try:
            if datetime.fromtimestamp(f.stat().st_mtime).astimezone() < day_start:
                continue   # last written before the day began: nothing from this day inside
        except OSError:
            continue
        out += [(ts, who, text[:THINK_CAP if "thinking" in who else TEXT_CAP])
                for ts, who, text in engine.read_transcript(f) if ts.date() == day]
    out += habits.noted(paths.state(), day)
    out.sort(key=lambda e: e[0])
    return out


def digest_lines(entries: list[tuple[datetime, str, str]]) -> str:
    """The entries as the digest writes them. A search before the night reads the same text, so a row made by day and
    the one the night makes are the same row."""
    return "\n".join(f"**{ts.strftime('%H:%M:%S')}** — {who}: " + daylog.said(re.sub(r"\n{3,}", "\n\n", text)) + "\n"
                     for ts, who, text in entries)


def digest_day(day: date, home: Path = HOME, found: list[tuple[type, Path]] | None = None) -> Path | None:
    entries = entries_for_day(day, transcripts(home) if found is None else found)
    if not entries:
        return None
    dest = home / "memory" / "sessions" / f"{day.isoformat()}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(f"# Session record {day.isoformat()} — what Agent thought and did inside each breath (distilled from "
                    f"the CLI's transcripts; {len(entries)} entries)\n\n" + digest_lines(entries), encoding="utf-8")
    return dest


def days_with_transcripts() -> list[date]:
    return sorted({ts.date() for engine, f in transcripts() for ts, _, _ in engine.read_transcript(f)})


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    arg = sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat()
    days = days_with_transcripts() if arg == "all" else [date.fromisoformat(arg)]
    for d in days:
        p = digest_day(d)
        print(f"{d}: {'written ' + p.name if p else 'no entries'}")
