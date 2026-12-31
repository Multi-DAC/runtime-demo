"""Session digests: what Agent thought and did inside each breath, distilled from Claude Code's
transcripts into memory/sessions/YYYY-MM-DD.md in the daily-log format. The raw JSONL stays where
Claude Code keeps it; the digest is the part that belongs to memory (committed, indexed, searchable).

    python sessions.py [YYYY-MM-DD]     digest one day (default: today)
    python sessions.py all              digest every day that has transcripts
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

HOME = Path(os.environ.get("AGENT_HOME", r"C:\Users\user\agent"))
TEXT_CAP = 2000
THINK_CAP = 4000   # Claude Code currently stores only a signature for thinking, not the text; kept in case that changes


def project_dir(home: Path = HOME) -> Path:
    """Claude Code keeps transcripts under ~/.claude/projects/<cwd with separators as '-'>."""
    name = str(home).replace(":", "-").replace("\\", "-").replace("/", "-")
    return Path.home() / ".claude" / "projects" / name


def _local(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError):
        return None


def _tool_summary(name: str, inp: dict) -> str:
    if not isinstance(inp, dict):
        return name
    for key in ("command", "file_path", "notebook_path", "query", "url", "pattern", "prompt", "text", "reason", "repo"):
        if key in inp and isinstance(inp[key], str):
            return f"{name}: {inp[key][:200]}".replace("\n", " ")
    try:
        return f"{name}: {json.dumps(inp, ensure_ascii=False)[:200]}"
    except (TypeError, ValueError):
        return name


def entries_for_day(day: date, pdir: Path | None = None) -> list[tuple[datetime, str, str]]:
    pdir = pdir or project_dir()
    out: list[tuple[datetime, str, str]] = []
    if not pdir.exists():
        return out
    day_start = datetime.combine(day, datetime.min.time()).astimezone()
    for f in sorted(pdir.glob("*.jsonl")):
        try:
            if datetime.fromtimestamp(f.stat().st_mtime).astimezone() < day_start:
                continue   # last written before the day began: nothing from this day inside
        except OSError:
            continue
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") != "assistant" or obj.get("isSidechain"):
                    continue
                ts = _local(obj.get("timestamp", ""))
                if not ts or ts.date() != day:
                    continue
                for block in (obj.get("message") or {}).get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    kind = block.get("type")
                    if kind == "text" and block.get("text", "").strip():
                        out.append((ts, "Agent", block["text"].strip()[:TEXT_CAP]))
                    elif kind == "thinking" and block.get("thinking", "").strip():
                        out.append((ts, "Agent (thinking)", block["thinking"].strip()[:THINK_CAP]))
                    elif kind == "tool_use":
                        out.append((ts, "tool", _tool_summary(block.get("name", "?"), block.get("input") or {})))
    out.sort(key=lambda e: e[0])
    return out


def digest_lines(entries: list[tuple[datetime, str, str]]) -> str:
    """The entries as the digest writes them. A search before the night reads the same text, so a row made by day and
    the one the night makes are the same row."""
    return "\n".join(f"**{ts.strftime('%H:%M:%S')}** — {who}: " + re.sub(r"\n{3,}", "\n\n", text) + "\n"
                     for ts, who, text in entries)


def digest_day(day: date, home: Path = HOME, pdir: Path | None = None) -> Path | None:
    entries = entries_for_day(day, pdir)
    if not entries:
        return None
    dest = home / "memory" / "sessions" / f"{day.isoformat()}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(f"# Session record {day.isoformat()} — what Agent thought and did inside each breath (distilled from "
                    f"Claude Code transcripts; {len(entries)} entries)\n\n" + digest_lines(entries), encoding="utf-8")
    return dest


def days_with_transcripts(pdir: Path | None = None) -> list[date]:
    pdir = pdir or project_dir()
    seen: set[date] = set()
    if not pdir.exists():
        return []
    for f in pdir.glob("*.jsonl"):
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"type":"assistant"' not in line and '"type": "assistant"' not in line:
                    continue
                m = re.search(r'"timestamp":\s*"([^"]+)"', line)
                ts = _local(m.group(1)) if m else None
                if ts:
                    seen.add(ts.date())
    return sorted(seen)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    arg = sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat()
    days = days_with_transcripts() if arg == "all" else [date.fromisoformat(arg)]
    for d in days:
        p = digest_day(d)
        print(f"{d}: {'written ' + p.name if p else 'no entries'}")
