"""How the agent and its body are, and what Operator can set, laid out for the page (body/channels/page.py)."""
from __future__ import annotations

import re
import subprocess
from datetime import datetime
from pathlib import Path

from . import channels, engines, orders, parts, paths, settings, store
from .machine import git
from .secrets import keyless, redacted
from .state import State

LATELY = 8                             # lines of the body's log that tell of something wrong
WORDS = [("/stop", "ends the current run, and nothing starts by itself until /go"), ("/pause", "lets the current run finish, then the same"),
         ("/go", "resumes, and lifts the daily limit until midnight"), ("/status", "current run, today's usage, what's next; works without the model"),
         ("/show <id>", "sends a proposal with every line that it would change"),
         ("ok <id>", "approves a proposal; no <id> and later <id> do what they say")]


def name(home: Path) -> str:
    """What the agent is called, from the first line of its first page."""
    for f in ("AGENTS.md", "CLAUDE.md"):
        try:
            m = re.match(r"\ufeff?#\s+(.{1,40})$", (home / f).read_text(encoding="utf-8", errors="replace").partition("\n")[0].strip())
        except OSError:
            continue
        if m:
            return m[1].strip()
    return "Agent"


def look(state: Path, home: Path) -> dict:
    """Everything at once; each piece by itself, so that one that can't be read doesn't hide the others."""
    out, now = {"name": name(home), "home": str(home), "words": WORDS}, datetime.now()
    for key, piece in (("mind", _mind), ("day", _day), ("channels", _channels), ("parts", _parts), ("lately", _lately), ("body", _body), ("copies", _copies), ("lasting", _lasting)):
        try:
            out[key] = piece(state, now)
        except Exception as e:  # noqa: BLE001
            out[key], out["unread"] = None, f"{out.get('unread', '')} {key}: {redacted(str(e))[:200]}".strip()
    return out


def _mind(state: Path, now: datetime) -> dict:
    from .config import load
    from .outage import signin_notice
    cfg, engine = load(), engines.active()
    row = settings.chosen(state, "model")
    with State(state) as db:
        notice = signin_notice(db.get("signin_ends"), now)
        snooze = db.get("snooze_until") or ""
    return {"engine": engine.cli, "now": parts.mind(), "usual": cfg.self_model, "chosen": row.get("model", "") if row.get("engine", "claude_code") == engine.name else "",
            "minds": engine.minds, "spare": cfg.fallback_model, "clerk": cfg.housekeeping_model, "effort": settings.chosen(state, "effort").get("level", ""),
            "efforts": settings.EFFORTS, "signin": notice[1] if notice else "", "capped": snooze[11:16] if snooze > now.isoformat() else ""}


def _day(state: Path, now: datetime) -> dict:
    day = now.date().isoformat()
    with State(state) as db:
        return {"held": orders.held(db, now), "used": orders.spent(db, day), "limit": paths.ruled("AGENT_DAY_TOKENS", "0"),
                "breaths": db.conn.execute("SELECT COUNT(*) FROM breaths WHERE ended >= ?", (day,)).fetchone()[0], "waiting": len(db.unanswered()),
                "quiet": "-".join(map(str, settings.quiet_hours()))}


def _channels(state: Path, now: datetime) -> list[dict]:
    with State(state) as db:
        return [{"label": channels.label(n), "trouble": db.get(f"trouble {n}") or "", "approves": channels.find(n).approves} for n in channels.chosen()]


def _parts(state: Path, now: datetime) -> dict:
    on = parts.switches()
    return {"rows": [{"name": p.name, "what": p.what, "why": p.why, "shown": p.shown, "on": on[p.name]} for p in parts.PARTS], "trouble": parts.trouble()}


def _lately(state: Path, now: datetime) -> list[str]:
    """What went wrong, from the body's log of today and yesterday."""
    try:
        with (state / "body.log").open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 400_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    wrong = [ln for ln in lines if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\S* (WARNING|ERROR|CRITICAL)\b", ln)]
    return [ln[:300] for ln in wrong if (now.date() - datetime.fromisoformat(ln[:10]).date()).days < 2][-LATELY:]


def _copies(state: Path, now: datetime) -> dict:
    from .records import copies
    return copies(paths.home(), now)


def _lasting(state: Path, now: datetime) -> dict:
    """What goes on for longer than a day: projects, work beside the agent's own, what it has promised and what it expects, and what can't simply be leaned on any more."""
    from . import bearings, outcomes, projects, side
    home, open_ = paths.home(), []
    for p in projects.open_ones(home):
        got = projects.read(p)
        open_.append([got["name"], got["next"] or got["goal"]])
    return {"projects": open_, "side": side.in_words(state, now), "owes": [[r.get("look_on") or "no day", r["what"]] for r in outcomes.waiting(home, outcomes.PROMISED)],
            "expects": [[outcomes.look(r), r["what"]] for r in outcomes.waiting(home)], "record": outcomes.record(home), "unsure": bearings.gather(home, state, now)["What is uncertain"]}


def _body(state: Path, now: datetime) -> dict:
    p = subprocess.run([*git(paths.runtime(), "log"), "-1", "--format=%h of %cs"], capture_output=True, text=True, timeout=15, env=keyless())
    beat = store.read_json(state / "heartbeat.json", {})
    return {"version": p.stdout.strip() if p.returncode == 0 else "", "pid": beat.get("pid"), "runtime": str(paths.runtime())}


def set_(state: Path, home: Path, what: str, which: str, value: str) -> str:
    """Operator sets one thing. Returns what was done; raises Unfit."""
    if what == "mind":
        got = settings.choose_mind(state, engines.active(), value)
        return f"model: {got or 'the default'}, from the next run on"
    if what == "effort":
        return f"effort: {settings.choose_effort(state, value) or 'set per task'}, from the next run on"
    if what == "limit":
        if (n := orders.tokens(value)) < 0:
            raise settings.Unfit(f"{value!r} is not a number of tokens, such as 2M, 500k or 0 for no limit")
        settings.save({"AGENT_DAY_TOKENS": value.strip()})
        return f"the day's limit is {n:,} tokens" if n else "there is no limit for the day"
    if what == "quiet":
        start, end = settings.set_quiet_hours(value)
        return f"no reminder of the sign-in from {start}:00 to {end}:00" if start != end else "a reminder of the sign-in may come at any hour"
    if what == "part":
        try:
            who = parts.switch(which, value == "on")
        except (KeyError, ValueError) as e:
            raise settings.Unfit(str(e).strip("'")) from None
        return f"{which} is {'on' if value == 'on' else 'off'} for {who or 'every model'}, from the next session on"
    raise settings.Unfit("there is no such setting")
