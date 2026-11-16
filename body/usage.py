"""What the week has cost so far, from what the body records, and roughly what that is on Operator's meter.

Costs are Claude Code's own API-price figures (total_cost_usd): a measure, not a bill. Two sources:
  breaths  body.db. Its cost_usd is the SESSION'S running total (it climbs breath by breath and starts
           again with each session), so one breath's cost is the rise over the breath before it.
  lanes    work/swarm/*/lanes/*/out.jsonl: each detached lane's result line, dated by when it was written.
Not seen: housekeeping sessions, and anything else on the account, Operator's own use
included, which the meter does count. A reading of the meter, recorded with calibrate_usage,
turns the measured cost into a share of the week. Readings disagree for exactly that reason, so the
line gives the cautious figure and the range.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
READINGS = "usage_meter.json"
LANE_CACHE = "usage_lanes.json"
LANE_GLOB = "work/swarm/*/lanes/*/out.jsonl"
TAIL = 262144


def week_start(now: datetime, spec: str | None = None) -> datetime:
    """The last weekly reset at or before `now` (USAGE_WEEK_RESET, default 'Tue 19:00', local time)."""
    spec = (spec or os.environ.get("USAGE_WEEK_RESET", "Tue 19:00")).strip().lower()
    m = re.fullmatch(r"([a-z]{3})[a-z]*\s+(\d{1,2}):(\d{2})", spec)
    wd, hh, mm = (DAYS.index(m.group(1)), int(m.group(2)), int(m.group(3))) if m and m.group(1) in DAYS else (1, 19, 0)
    start = (now - timedelta(days=(now.weekday() - wd) % 7)).replace(hour=hh, minute=mm, second=0, microsecond=0)
    return start if start <= now else start - timedelta(days=7)


def breath_costs(state_dir: Path) -> list[tuple[datetime, float]]:
    try:
        conn = sqlite3.connect(f"file:{state_dir / 'body.db'}?mode=ro", uri=True, timeout=10)
        rows = conn.execute("SELECT ended, session, cost_usd FROM breaths WHERE cost_usd IS NOT NULL ORDER BY id").fetchall()
        conn.close()
    except sqlite3.Error:
        return []
    prev: dict[str, float] = {}
    out = []
    for ended, session, cost in rows:
        before = prev.get(session, 0.0)
        prev[session] = cost
        try:
            out.append((datetime.fromisoformat(ended), cost - before if cost >= before else cost))
        except (TypeError, ValueError):
            continue
    return out


def _lane_cost(path: Path) -> float:
    """A lane's total, from the result line(s) at the end of its transcript."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - TAIL))
            tail = fh.read()
    except OSError:
        return 0.0
    best = 0.0
    for line in tail.splitlines():
        if b'"type":"result"' in line:
            try:
                best = max(best, float(json.loads(line).get("total_cost_usd") or 0))
            except (ValueError, TypeError, AttributeError):
                pass
    return best


def lane_costs(home: Path, state_dir: Path) -> list[tuple[datetime, float]]:
    cache_path = state_dir / LANE_CACHE
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    fresh, out = {}, []
    for f in home.glob(LANE_GLOB):
        try:
            st = f.stat()
        except OSError:
            continue
        sig = [st.st_mtime, st.st_size]
        hit = cache.get(str(f))
        cost = hit[2] if hit and hit[:2] == sig else _lane_cost(f)
        fresh[str(f)] = sig + [cost]
        if cost:
            out.append((datetime.fromtimestamp(st.st_mtime), cost))
    if fresh != cache:
        try:
            cache_path.write_text(json.dumps(fresh), encoding="utf-8")
        except OSError:
            pass
    return out


def spend(home: Path, state_dir: Path, since: datetime, until: datetime) -> dict:
    main = sum(c for t, c in breath_costs(state_dir) if since < t <= until)
    lanes = sum(c for t, c in lane_costs(home, state_dir) if since < t <= until)
    return {"main": main, "lanes": lanes, "total": main + lanes}


def readings(state_dir: Path) -> list[dict]:
    try:
        return json.loads((state_dir / READINGS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def add_reading(home: Path, state_dir: Path, pct: float, since: datetime | None = None,
                until: datetime | None = None, note: str = "", at: datetime | None = None) -> dict:
    """Record one reading of Operator's meter: `pct` of the week went on the stretch from `since` (default:
    this week's reset) to `until` (default: now)."""
    at = at or datetime.now()
    since = since or week_start(at)
    until = until or at
    s = spend(home, state_dir, since, until)
    r = {"at": at.isoformat(timespec="minutes"), "pct": float(pct), "since": since.isoformat(timespec="minutes"),
         "until": until.isoformat(timespec="minutes"), "cost": round(s["total"], 2), "note": note.strip()[:300]}
    rs = readings(state_dir) + [r]
    (state_dir / READINGS).write_text(json.dumps(rs, indent=2, ensure_ascii=False), encoding="utf-8")
    return r


def summary(home: Path, state_dir: Path, now: datetime | None = None) -> str:
    now = now or datetime.now()
    ws = week_start(now)
    week = spend(home, state_dir, ws, now)
    today = spend(home, state_dir, now.replace(hour=0, minute=0, second=0, microsecond=0), now)
    line = (f"usage this week (since the reset, {ws:%a %m-%d %H:%M}): ${week['total']:,.0f} at API prices "
            f"(your breaths ${week['main']:,.0f}, lanes ${week['lanes']:,.0f}); today ${today['total']:,.0f}")
    rates = [r["cost"] / r["pct"] for r in readings(state_dir)[-6:] if r.get("pct") and r.get("cost")]
    if not rates:
        return line + ". No meter reading recorded yet: when Operator reads his meter, record it with calibrate_usage."
    hi, lo = week["total"] / min(rates), week["total"] / max(rates)
    est = f"≈{hi:.0f}%" if hi - lo < 3 else f"≈{hi:.0f}% (cautious; the readings give {lo:.0f}–{hi:.0f}%)"
    return (line + f". On Operator's meter that is {est} of the week, from {len(rates)} reading"
            f"{'s' if len(rates) != 1 else ''}; the meter also counts Operator's own use.")
