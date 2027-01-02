"""Session digests: what Agent thought and did inside each breath, distilled from the CLI's own transcripts into
memory/sessions/YYYY-MM-DD.md in the daily-log format. The raw transcript stays where the CLI keeps it; the digest is
the part that belongs to memory (committed, indexed, searchable).

    python sessions.py night            digest today, and every day before it that has none yet, or none of its end
    python sessions.py [YYYY-MM-DD]     digest one day (default: today)
    python sessions.py all              digest every day that has transcripts
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from body import daylog, engines, habits, paths, store  # noqa: E402

HOME = paths.home()
TEXT_CAP = 2000
THINK_CAP = 4000
SETTLED = timedelta(hours=1)      # what is said before midnight can reach the transcript after it
COUNT = re.compile(r"; (\d+) entries\)")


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
    return entries_for_days({day}, found)[day]


def entries_for_days(days: set[date], found: list[tuple[type, Path]] | None = None) -> dict[date, list[tuple[datetime, str, str]]]:
    """Each transcript is read once, however many of the days it may hold: a busy agent's come to gigabytes."""
    out: dict[date, list[tuple[datetime, str, str]]] = {d: [] for d in days}
    for engine, f in transcripts() if found is None else found:
        try:
            if days and datetime.fromtimestamp(f.stat().st_mtime).date() < min(days):
                continue   # last written before the first of them began: nothing from them inside
        except OSError:
            continue
        for ts, who, text in engine.read_transcript(f):
            if ts.date() in out:
                out[ts.date()].append((ts, who, text[:THINK_CAP if "thinking" in who else TEXT_CAP]))
    for d, entries in out.items():
        entries += habits.noted(paths.state(), d)
        entries.sort(key=lambda e: e[0])
    return out


def digest_lines(entries: list[tuple[datetime, str, str]]) -> str:
    """The entries as the digest writes them. A search before the night reads the same text, so a row made by day and
    the one the night makes are the same row."""
    return "\n".join(f"**{ts.strftime('%H:%M:%S')}** — {who}: " + daylog.said(re.sub(r"\n{3,}", "\n\n", text)) + "\n"
                     for ts, who, text in entries)


def _dest(home: Path, day: date) -> Path:
    return home / "memory" / "sessions" / f"{day.isoformat()}.md"


def digest_day(day: date, home: Path = HOME, found: list[tuple[type, Path]] | None = None) -> Path | None:
    return _write(day, home, entries_for_day(day, transcripts(home) if found is None else found))


def _write(day: date, home: Path, entries: list[tuple[datetime, str, str]]) -> Path | None:
    """A record that is there and holds more is left as it is: the CLI has deleted a transcript of that day since."""
    dest = _dest(home, day)
    if not entries:
        return None
    try:
        with dest.open(encoding="utf-8") as f:
            had = COUNT.search(f.readline())
    except OSError:
        had = None
    if had and int(had[1]) > len(entries):
        os.utime(dest)                  # it has been looked at, and is not looked at again
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    store.put(dest, f"# Session record {day.isoformat()} — what Agent thought and did inside each breath (distilled from "
                    f"the CLI's transcripts; {len(entries)} entries)\n\n" + digest_lines(entries))
    return dest


# ------------------------------------------------------------------ what a night makes up for
def _nothing_in(state: Path) -> Path:
    return state / "days_without_sessions.json"


def wanting(home: Path = HOME, now: datetime | None = None, found: list[tuple[type, Path]] | None = None) -> list[date]:
    """The days before today that a transcript may have something of, and whose record is not there or was written before the day was over:
    the computer was off at night, or the night's work broke off."""
    today, days = (now or datetime.now()).date(), set()
    for engine, f in transcripts(home) if found is None else found:
        try:
            last = datetime.fromtimestamp(f.stat().st_mtime).date()
            first = next((ts.date() for ts, _, _ in engine.read_transcript(f)), last)
        except OSError:
            continue
        days |= {first + timedelta(days=n) for n in range((min(last, today - timedelta(days=1)) - first).days + 1)}
    days |= {d for f in (paths.state() / "calls").glob("*.jsonl") if (d := _as_day(f.stem)) and d < today}
    empty = set(store.read_json(_nothing_in(paths.state()), []))
    return sorted(d for d in days if not _over(home, d) and d.isoformat() not in empty)


def _as_day(name: str) -> date | None:
    try:
        return date.fromisoformat(name)
    except ValueError:
        return None


def _over(home: Path, day: date) -> bool:
    """Whether that day's record was written after it had ended."""
    try:
        return datetime.fromtimestamp(_dest(home, day).stat().st_mtime) >= datetime.combine(day + timedelta(days=1), datetime.min.time()) + SETTLED
    except OSError:
        return False


def night(home: Path = HOME, now: datetime | None = None) -> list[Path]:
    """Today's record as far as it goes, and whatever earlier days still want."""
    now, found = now or datetime.now(), transcripts(home)
    late = wanting(home, now, found)
    got = entries_for_days({*late, now.date()}, found)
    if nothing := [d.isoformat() for d in late if not got[d]]:             # else their transcripts would be read through every night
        with store.changing(_nothing_in(paths.state()), []) as empty:
            empty[:] = sorted({*empty, *nothing})
    return [p for d in sorted(got) if (p := _write(d, home, got[d]))]


def days_with_transcripts() -> list[date]:
    return sorted({ts.date() for engine, f in transcripts() for ts, _, _ in engine.read_transcript(f)})


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    arg = sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat()
    if arg == "night":
        print("written: " + (", ".join(p.stem for p in night()) or "nothing"))
        sys.exit()
    days = days_with_transcripts() if arg == "all" else [date.fromisoformat(arg)]
    for d in days:
        p = digest_day(d)
        print(f"{d}: {'written ' + p.name if p else 'no entries'}")
