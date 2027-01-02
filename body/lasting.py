"""What every lasting record has in common, whatever kind it is: a memory, a decision, a promise, an expectation.

Minds change and programs are written anew; these files are what goes on. So each says when it was written down, with which mind, and how it
hangs together with others. None of it is a graph to be kept up: a record names what it rests on, and the rest is worked out when somebody looks.

Every field beyond the first version's can be missing, and a reader makes do without it. So a home of the first version needs no conversion, and an
older runtime reads a newer home (docs/FORMATS.md, Versions)."""
from __future__ import annotations

import re
from pathlib import Path

from . import paths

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
                if not any((home / f / f"{name}.md").is_file() for f in (projects.FOLDER, projects.CLOSED)):
                    raise Unfit(f"there is no project {name!r}; the open ones: {', '.join(p.stem for p in projects.open_ones(home)) or 'none'}")
            elif not REF.fullmatch(name) or not there(home, name):
                raise Unfit(f"there is no record {name!r}")
            if name not in out.setdefault(kind, []):
                out[kind].append(name)
    return out


def links_of(row: dict) -> dict[str, list[str]]:
    """Those of a record as it was read. In the first version `links` was a list that said what `supersedes` says."""
    got = row.get("links")
    return {k: [str(n) for n in v] for k, v in got.items() if k in KINDS and isinstance(v, list)} if isinstance(got, dict) else {}


def in_words(got: dict[str, list[str]]) -> str:
    return "; ".join(f"{KINDS[k]} {', '.join(v)}" for k, v in got.items())
