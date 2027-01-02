"""What every lasting record has in common, whatever kind it is: a memory, a decision, a promise, an expectation.

Minds change and programs are written anew; these files are what goes on. So each says when it was written down, with which mind, and how it
hangs together with others. None of it is a graph to be kept up: a record names what it rests on, and the rest is worked out when somebody looks.

Every field beyond the first version's can be missing, and a reader makes do without it. So a home of the first version needs no conversion, and an
older runtime reads a newer home (docs/FORMATS.md, Versions)."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import paths

AGAIN = timedelta(hours=1)  # the very same call within so long is one that was sent twice: its answer got lost on the way
VERSION = 2                 # of the records' form. 1: until January 2027, without `format`
REF = re.compile(r"(?:itm|out|prm|prj)_[0-9a-z]{1,40}")
KINDS = {"derived_from": "rests on", "supports": "supports", "contradicts": "says otherwise than", "belongs_to": "belongs to the project"}


class Unfit(ValueError):
    """What is wrong with what was to be written down, for the one who writes it."""


def signed() -> dict:
    """The form, and the mind that is at work now."""
    from . import parts
    mind = paths.get("AGENT_MIND") or parts.mind()
    return {"format": VERSION, **({"mind": mind} if mind else {})}


def name(sign: str, seed: str, taken) -> str:
    """A name that no record has yet. Six digits make sixteen million, so among some thousand records two would come out alike before long, and the later one would
    be written over the earlier."""
    n = int(hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:6], 16)
    while taken(f"{sign}_{n:06x}"):
        n = (n + 1) % 0x1000000
    return f"{sign}_{n:06x}"


def read(path: Path) -> dict:
    """A record as its file has it; {} when it can't be read. Somebody may be mending it by hand, so it isn't moved aside, as it is where the body reads its own."""
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def to_change(path: Path) -> str:
    """The text of a file that is about to be written back. One that isn't UTF-8 would lose each sign that can't be read, and nobody would see it. Raises Unfit."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise Unfit(f"{path.name} is not saved as UTF-8, and writing in it would spoil what is there. Save it as UTF-8 first (an editor's Save As), and look whether every letter is right") from None


def olds(row: dict) -> list[str]:
    """What a memory takes the place of. Somebody who writes one by hand may put a single name there, or several in one line."""
    got = row.get("supersedes") or []
    return [n for n in re.split(r"[\s,;]+", got) if n] if isinstance(got, str) else [str(n) for n in got] if isinstance(got, list) else []


def reviews(row: dict) -> list[dict]:
    """Each time that somebody looked and found that it still holds, the oldest first."""
    before = row.get("reviewed_before") if isinstance(row.get("reviewed_before"), list) else []
    return [r for r in (*before, row.get("reviewed")) if isinstance(r, dict) and r.get("at")]


def review(row: dict, why: str, now: datetime) -> None:
    had = reviews(row)
    if had and had[-1].get("why") == why and str(had[-1]["at"]) > (now - AGAIN).isoformat():             # the same call once more
        return
    if had:
        row["reviewed_before"] = had
    row["reviewed"] = {"at": now.isoformat(timespec="seconds"), "why": why}


def words_of(row: dict, most: int = 240) -> str:
    """What a memory says, in short, where nobody has asked for that one. What a stranger may have written doesn't come unasked."""
    if row.get("outside"):
        return "(from outside, so its words stand only in itself: open_memory)"
    text = " ".join(str(row.get("content")).split())
    return text[:most] + (" …" if len(text) > most else "")


def says(home: Path, ref: str, most: int = 240) -> str:
    """The same of a record of any kind, by its name; "" when there is none."""
    folder = {"itm": "items", "out": "outcomes", "prm": "promises"}.get(ref[:3])
    if folder:
        row = read(home / "memory" / folder / f"{ref}.json")
        return words_of(row if folder == "items" else {"content": row.get("what")}, most) if row else ""
    from . import projects
    found = projects.find(home, ref)
    return words_of({"content": found[1]["text"]}, most) if found else ""


def there(home: Path, ref: str) -> bool:
    """Whether there is such a record."""
    from . import projects
    folder = {"itm": "items", "out": "outcomes", "prm": "promises"}.get(ref[:3])
    if folder:
        return (home / "memory" / folder / f"{ref}.json").is_file()
    return projects.find(home, ref) is not None


def links(said: str, home: Path, among: tuple[str, ...] = tuple(KINDS)) -> dict[str, list[str]]:
    """What somebody wrote as `derived_from itm_0469ed, out_1a2b3c; belongs_to the kiln`, as {kind: names}. Raises Unfit."""
    from . import projects
    out: dict[str, list[str]] = {}
    for piece in filter(None, (p.strip() for p in re.split(r"[;\n]", said))):
        kind, _, names = piece.partition(" ")
        kind = kind.strip(":").lower()
        if kind not in among or not names.strip(" :"):
            raise Unfit(f"{piece[:120]!r} is no link; the form is `{among[0]} itm_0469ed, itm_1a2b3c`, several with ';' between. The kinds: {', '.join(among)}")
        for name in filter(None, (n.strip(" :") for n in names.split(","))):
            if kind == "belongs_to":
                name = projects.slug(name)
                if not any(projects.where(home / f, name).is_file() for f in (projects.FOLDER, projects.CLOSED)):
                    raise Unfit(f"there is no project {name!r}; the open ones: {', '.join(p.stem for p in projects.open_ones(home)) or 'none'}")
            elif not REF.fullmatch(name) or not there(home, name):
                raise Unfit(f"there is no record {name!r}")
            elif name.startswith("prj_"):
                projects.fix_name(home, name)
            if name not in out.setdefault(kind, []):
                out[kind].append(name)
    return out


def links_of(row: dict) -> dict[str, list[str]]:
    """Those of a record as it was read. In the first version `links` was a list that said what `supersedes` says."""
    got = row.get("links")
    return {k: [str(n) for n in v] for k, v in got.items() if k in KINDS and isinstance(v, list)} if isinstance(got, dict) else {}


def in_words(got: dict[str, list[str]]) -> str:
    return "; ".join(f"{KINDS[k]} {', '.join(v)}" for k, v in got.items())
