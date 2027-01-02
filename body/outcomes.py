"""What is still to be seen, and what is still owed.

Advice is given, a guess is made, and the session in which it happened is gone before anything comes of it. So an agent never learns how often it is
right, nor how much its "surely" is worth. What it expects is written down here with the day on which it can be seen. That day it comes back, in the
orientation, and how it came out is written beside it. Nothing of this needs a mind but the looking.

A promise is the same kind of thing: it is said in passing and comes due when nobody remembers the talk. It used to hang on the handoff, which is written
anew each night, so that one night's oversight was the end of it. Now it stays until it is settled.

One file for each, in memory/outcomes/ and memory/promises/. What went wrong and is to go otherwise next time is a memory of its own kind
(own_mistake), which the exam asks about."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from . import lasting, store
from .lasting import Unfit  # noqa: F401 — what the functions here raise


@dataclass(frozen=True)
class Kind:
    folder: Path
    sign: str                     # how the names of its files begin
    came: tuple[str, ...]         # how one can come out


EXPECTED = Kind(Path("memory") / "outcomes", "out", ("right", "partly", "wrong", "never known"))
PROMISED = Kind(Path("memory") / "promises", "prm", ("kept", "withdrawn", "broken"))
KINDS = (EXPECTED, PROMISED)
FOLDER = EXPECTED.folder
ENOUGH = 5                 # settled ones from which a share says something
NEAR = 10                  # points to either side that count as "about as sure"
SHOWN, OWED = 5, 12


def day(said: str, today: date) -> date:
    """2027-03-01, or +10d, +3w."""
    if m := re.fullmatch(r"\+?\s*(\d{1,4})\s*([dw])\w*", said.strip(), re.I):
        return today + timedelta(days=int(m[1]) * (7 if m[2].lower() == "w" else 1))
    try:
        return date.fromisoformat(said.strip())
    except ValueError:
        raise Unfit(f"{said!r} is no day; write 2027-03-01, +10d or +3w") from None


def kind_of(ref: str) -> Kind | None:
    return next((k for k in KINDS if re.fullmatch(rf"{k.sign}_[0-9a-f]{{6}}", ref)), None)


def all_(home: Path, kind: Kind = EXPECTED) -> list[dict]:
    """Every one, oldest first. One that can't be read is left out here and stays where it is."""
    out = [(p, _read(p)) for p in (home / kind.folder).glob(f"{kind.sign}_*.json") if kind_of(p.stem)]
    return sorted((r for p, r in out if r.get("id") == p.stem and r.get("what") and (kind is PROMISED or r.get("look_on"))), key=lambda r: str(r.get("at")))


def _read(p: Path) -> dict:
    """{} when it can't be: somebody may be mending it by hand, so it isn't moved aside."""
    try:
        found = json.loads(p.read_text(encoding="utf-8-sig"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def unreadable(home: Path, kind: Kind = EXPECTED) -> list[str]:
    known = {r["id"] for r in all_(home, kind)}
    return sorted(p.name for p in (home / kind.folder).glob(f"{kind.sign}_*.json") if p.stem not in known)


def _keep(home: Path, kind: Kind, what: str, now: datetime, **more) -> dict:
    row = {"id": f"{kind.sign}_" + hashlib.sha1(f"{now.isoformat()}{what}".encode()).hexdigest()[:6], "at": now.isoformat(timespec="minutes"), "what": what,
           **{k: v for k, v in more.items() if v}, **lasting.signed()}
    (home / kind.folder).mkdir(parents=True, exist_ok=True)
    store.write_json(home / kind.folder / f"{row['id']}.json", row)
    return row


def expect(home: Path, what: str, look_on: str, sure: int = 0, why: str = "", now: datetime | None = None, links: str = "") -> dict:
    now = now or datetime.now()
    what, on = " ".join(what.split()), day(look_on, now.date())
    if len(what) < 8:
        raise Unfit("say what you expect, so that somebody who wasn't there can see whether it came about")
    if on <= now.date():
        raise Unfit(f"{on} is not in the future")
    if sure and not 50 <= sure <= 100:
        raise Unfit("`sure` is a percentage from 50 to 100; if you are less than 50% sure of it, you expect the opposite")
    return _keep(home, EXPECTED, what, now, sure=sure, why=" ".join(why.split()), look_on=on.isoformat(), links=lasting.links(links, home))


def promise(home: Path, what: str, to: str = "Operator", by: str = "", now: datetime | None = None, links: str = "") -> dict:
    now, what = now or datetime.now(), " ".join(what.split())
    if len(what) < 8:
        raise Unfit("say what you have promised, so that somebody who wasn't there can see whether it was done")
    on = day(by, now.date()) if by.strip() else None
    if on and on < now.date():
        raise Unfit(f"{on} is past")
    if twin := next((r for r in waiting(home, PROMISED) if r["what"].lower() == what.lower()), None):
        raise Unfit(f"it is on record already, as {twin['id']} of {str(twin['at'])[:10]}")
    return _keep(home, PROMISED, what, now, to=" ".join(to.split()) or "Operator", look_on=on.isoformat() if on else "", links=lasting.links(links, home))


def settle(home: Path, ref: str, came: str, what_happened: str, look_again: str = "", now: datetime | None = None) -> dict:
    now, came, told, ref = now or datetime.now(), came.strip().lower(), " ".join(what_happened.split()), ref.strip()
    kind = kind_of(ref)
    at = home / kind.folder / f"{ref}.json" if kind else None
    if not at or not at.is_file():
        raise Unfit(f"there is no {ref!r}")
    if not _read(at).get("what"):
        raise Unfit(f"{at.name} can't be read; put it right by hand first")
    if came not in (*kind.came, "not yet"):
        raise Unfit(f"`came` is one of: {', '.join(kind.came)}, not yet")
    if came != "never known" and not told:
        raise Unfit("say what happened, and how you know")
    if came == "not yet" and (on := day(look_again or "+7d", now.date())) <= now.date():
        raise Unfit(f"{on} is not in the future")
    with store.changing(at, {}) as row:
        if not row.get("what"):                            # somebody has it in hand at this moment; what it said must not be written over
            raise Unfit(f"{at.name} can't be read now; try again")
        if row.get("came"):                                # better known by now. What it was held for before counts no more, and isn't hidden
            row.setdefault("before", []).append({k: row.pop(k, None) for k in ("came", "happened", "settled")})
        if came == "not yet":
            row["look_on"] = on.isoformat()
            row.setdefault("looked", []).append(f"{now:%Y-%m-%d}: {told}")
        else:
            row |= {"came": came, "happened": told, "settled": now.isoformat(timespec="minutes")}
        return dict(row)


def waiting(home: Path, kind: Kind = EXPECTED) -> list[dict]:
    """What has not been settled, the next first; promises without a day after those with one, the oldest first."""
    return sorted((r for r in all_(home, kind) if not r.get("came")), key=lambda r: (str(r.get("look_on") or "9"), str(r.get("at"))))


def due(home: Path, today: date, kind: Kind = EXPECTED) -> list[dict]:
    return [r for r in all_(home, kind) if not r.get("came") and r.get("look_on") and str(r["look_on"]) <= today.isoformat()]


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


def line_of(row: dict, kind: Kind, today: date, most: int = 400) -> str:
    """One that is open, for whoever has to look after it."""
    what = f"{row['what'][:most]} … (the rest is in {kind.folder.as_posix()}/{row['id']}.json)" if len(row["what"]) > most else row["what"]
    on = str(row.get("look_on") or "")
    if kind is PROMISED:
        about = f"to {row.get('to') or 'Operator'}, {str(row['at'])[:10]}" + (f", {'DUE SINCE' if on < today.isoformat() else 'due TODAY' if on == today.isoformat() else 'by'}{'' if on == today.isoformat() else f' {on}'}" if on else "")
    else:
        about = f"of {str(row['at'])[:10]}" + (f", {row['sure']}% sure" if row.get("sure") else "") + (f", to be seen on {on}" if on > today.isoformat() else "")
    return f"{row['id']}, {about}: {what}" + (f" (You had looked before: {row['looked'][-1]})" if row.get("looked") else "")


def orientation(home: Path, today: date) -> list[str]:
    """What can be seen by now."""
    rows, broken = due(home, today), unreadable(home)
    spoilt = [f"These can't be read and need to be put right by hand, in {FOLDER.as_posix()}/: {', '.join(broken[:SHOWN])}."] if broken else []
    if not rows:
        return ["## What you expected", *spoilt] if spoilt else []
    return ["## Did it turn out as you said?", *(f"- {line_of(r, EXPECTED, today)}" for r in rows[:SHOWN]),
            *([f"- and {len(rows) - SHOWN} more, in {FOLDER.as_posix()}/"] if len(rows) > SHOWN else []),
            "Look where it can be looked up; where only Operator can know, ask when it fits. Then `settle` it, with what happened and not with what you had hoped."
            + (f" {told}" if (told := record(home)) else ""), *spoilt]


def owed(home: Path, today: date) -> list[str]:
    """Every promise that is still open, for a session that opens or was compacted."""
    rows, broken = waiting(home, PROMISED), unreadable(home, PROMISED)
    spoilt = [f"These can't be read and need to be put right by hand, in {PROMISED.folder.as_posix()}/: {', '.join(broken[:SHOWN])}."] if broken else []
    if not rows:
        return ["## What you have promised", *spoilt] if spoilt else []
    return ["## What you have promised, and not yet kept", *(f"- {line_of(r, PROMISED, today, 240)}" for r in rows[:OWED]),
            *([f"- and {len(rows) - OWED} more: where_things_stand shows them"] if len(rows) > OWED else []),
            "Once one is kept, or taken back, say so with `settle`.", *spoilt]


# ------------------------------------------------------------------ for the index
def rows(path: Path) -> list[dict]:
    """What was said, and as a second entry what came of it: each has its own day, so that a look at an earlier one doesn't know the end."""
    row, kind = _read(path), kind_of(path.stem)
    if not kind or not row.get("what"):
        raise ValueError("it says nothing that could be understood")
    sure, at, done = f" ({row['sure']}% sure)" if row.get("sure") else "", str(row.get("at") or ""), str(row.get("settled") or "")
    said = f"Promised to {row.get('to') or 'Operator'}" if kind is PROMISED else f"Expected{sure}"
    label = "promise" if kind is PROMISED else "expectation"
    stamp = lambda t: {"day": t[:10], "time": f"{t[11:16]}:00" if t[11:16] else ""}
    out = [{"ref": path.stem, **stamp(at), "kind": label, "settles": [],
            "text": f"{said}: {row['what']}" + (f" Because: {row['why']}" if row.get("why") else "") + (f" {'By' if kind is PROMISED else 'To be seen on'} {row['look_on']}." if row.get("look_on") else "")}]
    if row.get("came"):
        out.append({"ref": f"{path.stem}#came", **stamp(done), "kind": f"{label} {row['came']}", "settles": [path.stem],
                    "text": f"{'Promise' if kind is PROMISED else 'Expectation'} {row['came']}: {row['what']} What happened: {row.get('happened') or 'nobody knows'}"})
    return out
