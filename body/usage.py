"""How much of the week's limit is used, and what the work cost.

The meter  Claude Code prints Anthropic's own figure for the account into every breath's stream, once at the start
           and again when it moves ({"type": "rate_limit_event", ...}). It is what Operator's usage screen shows: the
           whole account, his own use included, against the limit as it is now, so a doubled week or a reset he
           presses is in it. The body keeps the last one and a log of the changes in state/usage_now.json.
           An estimate from the costs alone can be far out; this figure can't.
The costs   Claude Code's own API-price figures (total_cost_usd): a measure of which work is dear, not a bill.
  breaths  body.db. Its cost_usd is the SESSION'S running total (it climbs breath by breath and starts
           again with each session), so one breath's cost is the rise over the breath before it.
  lanes    each detached lane's result line, dated by when it was written. A lane that was stopped, or is
           still running, has none and counts as nothing, so the lanes' figure is a floor.
Readings recorded with calibrate_usage are used only while no figure of the meter's own has been seen.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .store import read_json, write_json

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
READINGS = "usage_meter.json"
LANE_CACHE = "usage_lanes.json"
# each at a fixed depth: "**" over the projects takes most of a minute
LANE_GLOBS = ("work/swarm/*/lanes/*/out.jsonl", "work/drives/*/lanes/*/out.jsonl", "work/drives/*/*/lanes/*/out.jsonl",
              "projects/*/lanes/*/out.jsonl", "projects/*/*/lanes/*/out.jsonl")
TAIL = 262144
NOW = "usage_now.json"
KEEP = timedelta(days=15)
JITTER = 3      # points: processes side by side each print the figure they last heard, so it can step back a little


def note_meter(state_dir: Path, ev: dict, at: datetime | None = None) -> None:
    """Keep what a `rate_limit_event` says about the week. An event without the week's share changes nothing."""
    info = ev.get("rate_limit_info") or {}
    week = (info.get("unifiedWindows") or {}).get("seven_day") or {}
    if not isinstance(week.get("utilization"), (int, float)):
        return
    at = (at or datetime.now()).replace(microsecond=0)
    pct = round(week["utilization"] * 100, 1)
    resets = week.get("resetsAt") or week.get("resets_at")
    log = [r for r in read_json(state_dir / NOW, {}).get("log", []) if datetime.fromisoformat(r[0]) > at - KEEP]
    if not log or log[-1][1] != pct:
        log.append([at.isoformat(), pct])
    write_json(state_dir / NOW, {"at": at.isoformat(), "pct": pct, "status": week.get("status") or info.get("status"),
                                 "resets": datetime.fromtimestamp(resets).isoformat() if resets else None, "log": log})


def meter(state_dir: Path, now: datetime) -> str:
    """The meter in one sentence, or "" when no breath has seen it since the week's last reset."""
    try:
        m = read_json(state_dir / NOW, {})
        at = datetime.fromisoformat(m["at"])
        resets = datetime.fromisoformat(m["resets"]) if m.get("resets") else None
    except (OSError, KeyError, TypeError, ValueError):
        return ""
    if resets and now >= resets:
        return ""
    # what it rose in the last day; a real fall is a reset, and what stands after it was used since
    since, rose, top = now - timedelta(days=1), 0.0, None
    for t, pct in m["log"]:
        reset = top is not None and pct < top - JITTER
        if top is not None and datetime.fromisoformat(t) > since:
            rose += pct if reset else max(0.0, pct - top)
        top = pct if reset or top is None else max(top, pct)
    line = f"Operator's meter: {m['pct']:g}% of the week used (Anthropic's figure, {at:%a %H:%M}, the whole account)"
    if resets:
        line += f", resets {resets:%a %m-%d %H:%M}"
    line += f"; it rose {rose:g} points in the last 24 hours"
    if resets and rose:
        ends = m["pct"] + rose * (resets - now) / timedelta(days=1)
        line += f", which would make {ends:.0f}% by the reset" + (" — OVER THE LIMIT" if ends > 100 else "")
    if m.get("status") not in (None, "allowed"):
        line += f"; status {m['status']}"
    return line


def week_start(now: datetime, spec: str | None = None) -> datetime:
    """The last weekly reset at or before `now`: Monday 00:00 unless USAGE_WEEK_RESET ('Tue 19:00', local time) says
    when the account's own week turns over."""
    m = re.fullmatch(r"([a-z]{3})[a-z]*\s+(\d{1,2}):(\d{2})", (spec or os.environ.get("USAGE_WEEK_RESET", "")).strip().lower())
    wd, hh, mm = (DAYS.index(m.group(1)), int(m.group(2)), int(m.group(3))) if m and m.group(1) in DAYS else (0, 0, 0)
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
    for f in (f for g in LANE_GLOBS for f in home.glob(g)):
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
    line = (f"usage since {ws:%a %m-%d %H:%M}: ${week['total']:,.0f} at API prices "
            f"(your breaths ${week['main']:,.0f}, finished lanes ${week['lanes']:,.0f}); today ${today['total']:,.0f}")
    seen = meter(state_dir, now)
    if seen:
        return f"{seen}. {line[0].upper()}{line[1:]}"
    rates = [r["cost"] / r["pct"] for r in readings(state_dir)[-6:] if r.get("pct") and r.get("cost")]
    line += ". No breath has seen the meter itself since the reset"
    if not rates:
        return line + ". No meter reading recorded either: ask Operator, and record it with calibrate_usage."
    hi, lo = week["total"] / min(rates), week["total"] / max(rates)
    est = f"≈{hi:.0f}%" if hi - lo < 3 else f"≈{hi:.0f}% (cautious; the readings give {lo:.0f}–{hi:.0f}%)"
    return (line + f"; a guess from the costs is {est} of the week, from {len(rates)} reading"
            f"{'s' if len(rates) != 1 else ''}. It can be far out: trust Operator's screen over it.")
