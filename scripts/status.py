"""How the agent's runtime is doing.   python scripts/status.py      It only reads."""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import paths, procs, service  # noqa: E402


def _tail(p: Path, n: int) -> list[str]:
    try:
        return p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []


def lines(state: Path) -> list[str]:
    out = ["== what the system starts", *(f"  {service.name(w)}: {service.state(w)}" for w in (service.BODY, service.PILOT)), "== runtime"]
    pid, _ = procs.locked_by(state)
    out.append(f"  pid {pid}: {'running' if procs.lock_holder(state) else 'NOT RUNNING'}" if pid else "  never started, or stopped in good order")
    if (state / "heartbeat.json").is_file():
        out.append(f"  heartbeat {time.time() - (state / 'heartbeat.json').stat().st_mtime:.0f}s ago")
    try:
        s = json.loads((state / "session.json").read_text(encoding="utf-8"))
        out.append(f"  session {str(s['id'])[:8]} since {s.get('started_at')}, {s.get('breaths')} runs, the last {s.get('last_breath_at')} "
                   f"({s.get('last_kind')}/{s.get('last_label')})" if s.get("id") else "  no open session")
    except (OSError, ValueError):
        pass
    for f in ("rotate_requested.json", "restart_requested.json", "effort.json", "model.json"):
        if (state / f).is_file():
            out.append(f"  {f}: {' '.join((state / f).read_text(encoding='utf-8', errors='replace').split())}")
    if (state / "body.db").is_file():
        try:
            c = sqlite3.connect(f"{(state / 'body.db').as_uri()}?mode=ro", uri=True)
            out.append("== recent runs")
            out += ["  " + " ".join(map(str, r)) for r in c.execute(
                "SELECT ended, kind, label, model, turns, cache_read, output_tokens FROM breaths ORDER BY id DESC LIMIT 8")]
            out.append(f"  unanswered: {c.execute('SELECT COUNT(*) FROM inbox WHERE answered_at IS NULL').fetchone()[0]}")
            today = c.execute("SELECT group_concat(name || '(' || status || ')', ', ') FROM drives WHERE date = date('now', 'localtime')").fetchone()[0]
            out.append(f"  tasks today: {today or 'none'}")
            c.close()
        except sqlite3.Error as e:
            out.append(f"  body.db can't be read: {e}")
    from body.records import copies
    got = copies(paths.home(), datetime.now())
    out += ["== backup", *(f"  {x}" for x in (got["there"], got["trouble"] and f"TROUBLE: {got['trouble']}") if x)]
    return out + ["== body.log", *("  " + x for x in _tail(state / "body.log", 12)), "== watchdog", *("  " + x for x in _tail(state / "pilot_light.log", 3))]


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.stdout.reconfigure(encoding="utf-8")
    paths.load_env()
    print("\n".join(lines(paths.state())))
