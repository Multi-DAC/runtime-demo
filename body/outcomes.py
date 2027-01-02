"""Whether it turned out as the agent said.

Advice is given, a guess is made, and the session in which it happened is gone before anything comes of it. So an agent never learns how often it is
right, nor how much its "surely" is worth. What it expects is written down here with the day on which it can be seen. That day it comes back, in the
orientation, and how it came out is written beside it. Nothing of this needs a mind but the looking.

One file for each in memory/outcomes/. What went wrong and is to go otherwise next time is a memory of its own kind (own_mistake), which the exam asks about."""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from . import store

FOLDER = Path("memory") / "outcomes"
CAME = ("right", "partly", "wrong", "never known")
ENOUGH = 5                 # settled ones from which a share says something
NEAR = 10                  # points to either side that count as "about as sure"
SHOWN = 5
ID = re.compile(r"out_[0-9a-f]{6}")


class Unfit(ValueError):
    pass


def day(said: str, today: date) -> date:
    """2027-03-01, or +10d, +3w."""
    if m := re.fullmatch(r"\+?\s*(\d{1,4})\s*([dw])\w*", said.strip(), re.I):
        return today + timedelta(days=int(m[1]) * (7 if m[2].lower() == "w" else 1))
    try:
        return date.fromisoformat(said.strip())
    except ValueError:
        raise Unfit(f"{said!r} is no day; write 2027-03-01, +10d or +3w") from None


def all_(home: Path) -> list[dict]:
    """Every one, oldest first. One that can't be read is left out here and stays where it is."""
    out = []
    for p in (home / FOLDER).glob("out_*.json"):
        try:
            out.append(store.read_json(p, {}))
        except OSError:
            continue
    return sorted((r for r in out if r.get("id")), key=lambda r: str(r.get("at")))


def expect(home: Path, what: str, look_on: str, sure: int = 0, why: str = "", now: datetime | None = None) -> dict:
    now = now or datetime.now()
    what, on = " ".join(what.split()), day(look_on, now.date())
    if len(what) < 8:
        raise Unfit("say what you expect, so that somebody who wasn't there can see whether it came about")
    if on <= now.date():
        raise Unfit(f"{on} is not in the future")
    if sure and not 50 <= sure <= 100:
        raise Unfit("`sure` is a percentage from 50 to 100; if you are less than 50% sure of it, you expect the opposite")
    row = {"id": "out_" + hashlib.sha1(f"{now.isoformat()}{what}".encode()).hexdigest()[:6], "at": now.isoformat(timespec="minutes"), "what": what[:1000],
           **({"sure": sure} if sure else {}), **({"why": " ".join(why.split())[:1000]} if why.strip() else {}), "look_on": on.isoformat()}
    (home / FOLDER).mkdir(parents=True, exist_ok=True)
    store.write_json(home / FOLDER / f"{row['id']}.json", row)
    return row


def settle(home: Path, ref: str, came: str, what_happened: str, look_again: str = "", now: datetime | None = None) -> dict:
    now, came, told = now or datetime.now(), came.strip().lower(), " ".join(what_happened.split())
    at = home / FOLDER / f"{ref.strip()}.json"
    if not ID.fullmatch(ref.strip()) or not at.is_file():
        raise Unfit(f"there is no {ref!r}")
    if came not in (*CAME, "not yet"):
        raise Unfit(f"`came` is one of: {', '.join(CAME)}, not yet")
    if came != "never known" and not told:
        raise Unfit("say what happened, and how you know")
    if came == "not yet" and (on := day(look_again or "+7d", now.date())) <= now.date():
        raise Unfit(f"{on} is not in the future")
    with store.changing(at, {}) as row:
        if came == "not yet":
            row["look_on"] = on.isoformat()
            row.setdefault("looked", []).append(f"{now:%Y-%m-%d}: {told[:300]}")
        else:
            row |= {"came": came, "happened": told[:1000], "settled": now.isoformat(timespec="minutes")}
        return dict(row)


def waiting(home: Path) -> list[dict]:
    """What has not been settled, the next first."""
    return sorted((r for r in all_(home) if not r.get("came")), key=lambda r: str(r.get("look_on")))


def due(home: Path, today: date) -> list[dict]:
    return [r for r in all_(home) if not r.get("came") and str(r.get("look_on")) <= today.isoformat()]


def _share(rows: list[dict]) -> str:
    good, half = (sum(r["came"] == c for r in rows) for c in ("right", "partly"))
    return f"{good} of {len(rows)} came out right" + (f" and {half} in part" if half else "")


def record(home: Path, near: int = 0) -> str:
    """How often it has been right, in a line; with `near`, only where it was about that sure. "" while there is too little to tell."""
    told = [r for r in all_(home) if r.get("came") in ("right", "partly", "wrong")]
    if near:
        like = [r for r in told if r.get("sure") and abs(r["sure"] - near) <= NEAR]
        return f"Where you were about {near}% sure before, {_share(like)}." if len(like) >= ENOUGH else ""
    if len(told) < ENOUGH:
        return ""
    high = [r for r in told if (r.get("sure") or 0) >= 80]
    return f"Of what you expected so far, {_share(told)}." + (f" Where you were 80% sure or more, {_share(high)}." if len(high) >= ENOUGH else "")


def orientation(home: Path, today: date) -> list[str]:
    """What can be seen by now."""
    rows = due(home, today)
    if not rows:
        return []
    return ["## Did it turn out as you said?",
            *(f"- {r['id']}, of {str(r['at'])[:10]}{f', {r["sure"]}% sure' if r.get('sure') else ''}: {r['what'][:400]}"
              + (f" (You had looked before: {r['looked'][-1]})" if r.get("looked") else "") for r in rows[:SHOWN]),
            *([f"- and {len(rows) - SHOWN} more, in {FOLDER.as_posix()}/"] if len(rows) > SHOWN else []),
            "Look where it can be looked up; where only Operator can know, ask when it fits. Then settle_outcome, with what happened and not with what you had hoped."
            + (f" {told}" if (told := record(home)) else "")]
