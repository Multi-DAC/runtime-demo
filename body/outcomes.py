"""What is still to be seen, and what is still owed.

Advice is given, a guess is made, and the session in which it happened is gone before anything comes of it. So an agent never learns how often it is
right, nor how much its "surely" is worth. What it expects is written down here with the day on which it can be seen. That day it comes back, in the
orientation, and how it came out is written beside it. Nothing of this needs a mind but the looking.

A promise is the same kind of thing: it is said in passing and comes due when nobody remembers the talk. It used to hang on the handoff, which is written
anew each night, so that one night's oversight was the end of it. Now it stays until it is settled.

One file for each, in memory/outcomes/ and memory/promises/. What went wrong and is to go otherwise next time is a memory of its own kind
(own_mistake), which the exam asks about."""
from __future__ import annotations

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
SHOWN = 5
OWED, IN_SHORT = 12, 60    # so many promises are shown with all they say, and so many at all; the rest are counted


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
    out = [(p, lasting.read(p)) for p in (home / kind.folder).glob(f"{kind.sign}_*.json") if kind_of(p.stem)]
    return sorted((r for p, r in out if r.get("id") == p.stem and r.get("what") and (kind is PROMISED or r.get("look_on"))), key=lambda r: str(r.get("at")))


def look(row: dict) -> str:
    """The day on which it is looked at next. `look_on` is the one that was named at first, and stays what it was: a promise that was put off is still late."""
    return str(row.get("look_again") or row.get("look_on") or "")


def _sure(row: dict) -> int:
    return row["sure"] if isinstance(row.get("sure"), int) else 0


def unreadable(home: Path, kind: Kind = EXPECTED) -> list[str]:
    known = {r["id"] for r in all_(home, kind)}
    return sorted(p.name for p in (home / kind.folder).glob(f"{kind.sign}_*.json") if p.stem not in known)


def _keep(home: Path, kind: Kind, what: str, now: datetime, **more) -> dict:
    (home / kind.folder).mkdir(parents=True, exist_ok=True)
    ref = lasting.name(kind.sign, f"{now.isoformat()}{what}", lambda r: (home / kind.folder / f"{r}.json").exists())
    row = {"id": ref, "at": now.isoformat(timespec="minutes"), "what": what, **{k: v for k, v in more.items() if v}, **lasting.signed()}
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
    if twin := next((r for r in waiting(home) if r["what"] == what and r.get("look_on") == on.isoformat() and str(r.get("at")) > (now - lasting.AGAIN).isoformat()), None):
        return twin                            # the same call, sent once more because its answer got lost
    return _keep(home, EXPECTED, what, now, sure=sure, why=" ".join(why.split()), look_on=on.isoformat(), links=lasting.links(links, home))


def promise(home: Path, what: str, to: str = "Operator", by: str = "", now: datetime | None = None, links: str = "") -> dict:
    now, what = now or datetime.now(), " ".join(what.split())
    if len(what) < 8:
        raise Unfit("say what you have promised, so that somebody who wasn't there can see whether it was done")
    on = day(by, now.date()) if by.strip() else None
    if on and on < now.date():
        raise Unfit(f"{on} is past")
    to = " ".join(to.split()) or "Operator"
    if twin := next((r for r in waiting(home, PROMISED) if r["what"].lower() == what.lower() and str(r.get("to") or "Operator").lower() == to.lower()), None):
        if str(twin.get("at")) > (now - lasting.AGAIN).isoformat() and str(twin.get("look_on") or "") == (on.isoformat() if on else ""):
            return twin                        # the same call, sent once more
        raise Unfit(f"it is on record already, as {twin['id']} of {str(twin.get('at'))[:10]}")
    return _keep(home, PROMISED, what, now, to=to, look_on=on.isoformat() if on else "", links=lasting.links(links, home))


def settle(home: Path, ref: str, came: str, what_happened: str, look_again: str = "", now: datetime | None = None) -> dict:
    now, came, told, ref = now or datetime.now(), came.strip().lower(), " ".join(what_happened.split()), ref.strip()
    kind = kind_of(ref)
    at = home / kind.folder / f"{ref}.json" if kind else None
    if not at or not at.is_file():
        raise Unfit(f"there is no {ref!r}")
    if not (have := lasting.read(at)).get("what"):
        raise Unfit(f"{at.name} can't be read; put it right by hand first")
    if came not in (*kind.came, "not yet", "holds"):
        raise Unfit(f"`came` is one of: {', '.join(kind.came)}, not yet, holds")
    if came == "holds" and have.get("came"):
        raise Unfit(f"it is settled already, as {have['came']}")
    if came != "never known" and not told:
        raise Unfit("say what happened, and how you know")
    if came == "not yet" and (on := day(look_again or "+7d", now.date())) <= now.date():
        raise Unfit(f"{on} is not in the future")
    with store.changing(at, {}) as row:
        if not row.get("what"):                            # somebody has it in hand at this moment; what it said must not be written over
            raise Unfit(f"{at.name} can't be read now; try again")
        if came == "holds":                                # what it was made from has changed, and it stands all the same
            lasting.review(row, told, now)
            return dict(row)
        if row.get("came") == came and row.get("happened") == told and str(row.get("settled")) > (now - lasting.AGAIN).isoformat():             # the same call once more
            return dict(row)
        if row.get("came"):                                # better known by now. What it was held for before counts no more, and isn't hidden
            row.setdefault("before", []).append({k: row.pop(k, None) for k in ("came", "happened", "settled")})
        if came == "not yet":
            row["look_again"], looked = on.isoformat(), f"{now:%Y-%m-%d}: {told}"
            if looked not in row.setdefault("looked", [])[-1:]:
                row["looked"].append(looked)
        else:
            row |= {"came": came, "happened": told, "settled": now.isoformat(timespec="minutes")}
        return dict(row)


def waiting(home: Path, kind: Kind = EXPECTED) -> list[dict]:
    """What has not been settled, the next first; promises by the day for which they were given, and those without one after them, the oldest first."""
    return sorted((r for r in all_(home, kind) if not r.get("came")), key=lambda r: (str(r.get("look_on") or "9") if kind is PROMISED else look(r), str(r.get("at"))))


def due(home: Path, today: date, kind: Kind = EXPECTED) -> list[dict]:
    return [r for r in all_(home, kind) if not r.get("came") and look(r) and look(r) <= today.isoformat()]


def _share(rows: list[dict]) -> str:
    good, half = (sum(r["came"] == c for r in rows) for c in ("right", "partly"))
    return f"{good} of {len(rows)} came out right" + (f" and {half} in part" if half else "")


def record(home: Path, near: int = 0) -> str:
    """How often it has been right, in a line; with `near`, only where it was about that sure. "" while there is too little to tell."""
    told = [r for r in all_(home) if r.get("came") in ("right", "partly", "wrong")]
    if near:
        like = [r for r in told if _sure(r) and abs(_sure(r) - near) <= NEAR]
        return f"Where you were about {near}% sure before, {_share(like)}." if len(like) >= ENOUGH else ""
    if len(told) < ENOUGH:
        return ""
    high = [r for r in told if _sure(r) >= 80]
    return f"Of what you expected so far, {_share(told)}." + (f" Where you were 80% sure or more, {_share(high)}." if len(high) >= ENOUGH else "")


def line_of(row: dict, kind: Kind, today: date, most: int = 400) -> str:
    """One that is open, for whoever has to look after it."""
    what = str(row["what"])
    what = f"{what[:most]} … (the rest is in {kind.folder.as_posix()}/{row['id']}.json)" if len(what) > most else what
    on, again, now_, said = str(row.get("look_on") or ""), str(row.get("look_again") or ""), today.isoformat(), str(row.get("at") or "some day")[:10]
    if kind is PROMISED:
        about = f"to {row.get('to') or 'Operator'}, {said}" + (f", {'DUE SINCE' if on < now_ else 'due TODAY' if on == now_ else 'by'}{'' if on == now_ else f' {on}'}" if on else "")
    else:
        about = f"of {said}" + (f", {_sure(row)}% sure" if _sure(row) else "") + (f", {'to be' if on > now_ else 'was to be'} seen on {on}" if on > now_ or again else "")
    about += f", to be looked at again on {again}" if again > now_ else ""
    looked = row.get("looked") if isinstance(row.get("looked"), list) else []
    return f"{row['id']}, {about}: {what}" + (f" (You had looked before: {looked[-1]})" if looked else "")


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
    return ["## What you have promised, and not yet kept", *(f"- {line_of(r, PROMISED, today, 240 if n < OWED else 80)}" for n, r in enumerate(rows[:IN_SHORT])),
            *([f"- and {len(rows) - IN_SHORT} more, in {PROMISED.folder.as_posix()}/"] if len(rows) > IN_SHORT else []),
            "Once one is kept, or taken back, say so with `settle`.", *spoilt]


# ------------------------------------------------------------------ for the index
def rows(path: Path) -> list[dict]:
    """What was said, and as further entries what came of it, also what was held to have come of it before: each has its own day, so that a look at an earlier one
    doesn't know the end."""
    row, kind = lasting.read(path), kind_of(path.stem)
    if not kind or not row.get("what"):
        raise ValueError("it says nothing that could be understood")
    sure, at = f" ({_sure(row)}% sure)" if _sure(row) else "", str(row.get("at") or "")
    said = f"Promised to {row.get('to') or 'Operator'}" if kind is PROMISED else f"Expected{sure}"
    label = "promise" if kind is PROMISED else "expectation"
    stamp = lambda t: {"day": t[:10], "time": f"{t[11:16]}:00" if t[11:16] else ""}
    out = [{"ref": path.stem, **stamp(at), "kind": label, "settles": [],
            "text": f"{said}: {row['what']}" + (f" Because: {row['why']}" if row.get("why") else "") + (f" {'By' if kind is PROMISED else 'To be seen on'} {row['look_on']}." if row.get("look_on") else "")}]
    before = [v for v in row.get("before") or [] if isinstance(v, dict) and v.get("came")]
    for n, v in enumerate([*before, *([row] if row.get("came") else [])]):
        last = v is row
        out.append({"ref": f"{path.stem}#came" if last else f"{path.stem}#came.{n}", **stamp(str(v.get("settled") or "")), "kind": f"{label} {v['came']}",
                    "settles": [out[-1]["ref"]] if n else [path.stem] if row.get("came") else [],             # one that was opened again is not settled by what was said of it before
                    "text": f"{'Promise' if kind is PROMISED else 'Expectation'} {v['came']}{'' if last else ', as it was seen then'}: {row['what']} What happened: {v.get('happened') or 'nobody knows'}"})
    return out
