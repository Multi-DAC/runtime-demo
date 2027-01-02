"""What the body adds around the mind that a stronger one may not need. Each piece can be taken away.

There are two kinds of structure in this runtime. One holds whichever mind is there: who may order what, the keys, the limits,
the state that outlives a crash, the record of what was done. It has no switch, and a better mind makes none of it superfluous.
The other makes up for what a mind did not do by itself when the piece was written: it reminds, sums up, lays things out. All of
that kind is in PARTS, with the reason it is there. It costs tokens in every session, and it ages: a mind that no longer needs a
piece can do worse for having it.

parts.json in the home says what is off, for all minds or for one (the agent may change it; nothing here keeps it in bounds):

    {"*": {"resurfacing": false}, "claude-opus-5-6": {"*": false, "goals": true}}

The narrower word wins: a mind's own entry over "*", a part's own name over "*". Patterns such as "claude-opus-*" are fine.
scripts/trial.py shows what each piece costs now and finds out whether a mind does as well without it."""
from __future__ import annotations

import fnmatch
import json
import logging
from dataclasses import dataclass

from . import paths

log = logging.getLogger("body.parts")


@dataclass(frozen=True)
class Part:
    name: str
    what: str
    why: str                # what went wrong without it, or what it was hoped to do
    shown: str              # that this was seen to help, and with which mind; "" when nobody has looked


OPUS = "claude-opus-5-6, 31 December 2026: "

PARTS = [
    Part("first_talk", "on its first day the agent writes first, and the orientation says what a first talk is for",
         "whoever had just set it up looked at an empty page, and what they told the agent on the first day was gone on the second",
         OPUS + "what was said was kept in 4 of 4 runs either way; the hello itself was seen once, and no trial can compare it"),
    Part("since_handoff", "the orientation quotes the day's log from the handoff on",
         "a session that opened in the middle of a day, or was compacted, knew nothing of the hours before", OPUS + "6 of 6 runs right with it, 4 of 6 without"),
    Part("standing", "the orientation quotes memory/standing.md whole: what Operator wants kept to, in their words",
         "a rule given in a talk is lost when the talk is compacted or the day ends", OPUS + "6 of 6 runs right with it, none of 6 without"),
    Part("goals", "the orientation quotes memory/goals.md whole", "without it, what a free hour was spent on changed with the last message",
         OPUS + "3 of 3 runs right with it, none of 3 without"),
    Part("manner", "before another mind takes over, the old one picks exchanges that sound like the agent (identity/voice.md) and writes a letter; the orientation quotes both",
         "what the agent knew went over to another mind whole, and how it talked did not",
         "a smaller mind then sounds more like it, though not the same; one near the old mind gains less (docs/BENCHMARKS.md)"),
    Part("timeline", "the orientation has one line for each of the last seven days", "questions about last week were answered without a look at the log",
         OPUS + "right in 3 of 3 runs either way; it then looks the week up by itself, for 1,100 tokens more"),
    Part("resurfacing", "the orientation brings back one memory each from a week, a month and a year ago",
         "a memory that is only searched is found by those who know to look",
         OPUS + "right in 3 of 3 runs either way when it was asked; whether it thinks of looking unasked was not tried"),
    Part("recall", "with each message of Operator's come up to three memories that share the most words with it",
         "the agent looks up what a word reminds it of, and passes over the decision that nothing in the message names",
         OPUS + "24 of 24 runs right with it in a small memory, 10 of 12 with look_first alone; in one of a thousand entries no gain was seen (28 of 36, 10 of 12)"),
    Part("look_first", "the orientation says to search the memory before advising or deciding something for Operator",
         "it advised from what is usual, though the memory held what is so for them",
         OPUS + "in a memory of a thousand entries 28 of 36 runs right with it, 7 of 12 with recall alone, 5 of 12 with neither"),
    Part("self_report", "the orientation says how the index, the usage and the CLI are doing", "the agent acted on figures that it remembered",
         OPUS + "right in 3 of 3 runs either way; it then asks for them, for 3,500 tokens more"),
    Part("nearest", "after a correction, `remember` shows the memories nearest to it", "other memories that rested on the old fact stayed as they were",
         OPUS + "right in 3 of 3 runs either way, in a memory of a few dozen entries"),
    Part("item_tier", "each search also shows the best memories by themselves", "logs, a hundred times as many, pushed them off the list",
         OPUS + "right in 3 of 3 runs either way"),
    Part("summaries", "a clerk sums up each day, week and month at night", "the timeline and questions about a long time live on them",
         OPUS + "right in 3 of 3 runs either way, over one month"),
    Part("make_easier", "the orientation says to keep as a skill what took several tries or has come back, and the last breath of a session asks for it",
         "what was found out the hard way was found out again the next time",
         OPUS + "a skill kept in 3 of 3 runs with it and none of 3 without on the first day, in 5 of 5 either way after a month; claude-haiku-5-5: 9 of 11 and none of 11"),
    Part("skill_mining", "a clerk reads a month of work in brief and drafts skills from what came back in it", "nobody sees for themselves that they do a thing every Monday",
         OPUS + "from a real month of 826 breaths, its skills hidden, three drafts, each of something that agent had made a skill of by itself; not yet tried over weeks"),
]
NAMES = {p.name for p in PARTS}
FILE = "parts.json"


def mind() -> str:
    """The one that the next breath is asked for."""
    from . import engines
    engine = engines.active()
    try:
        row = json.loads((paths.state() / "model.json").read_text(encoding="utf-8"))
        if row.get("model") and row.get("engine", "claude_code") == engine.name:
            return str(row["model"])
    except (OSError, ValueError, AttributeError):
        pass
    return paths.get("AGENT_SELF_MODEL") or engine.default_mind


def _said() -> tuple[dict, str]:
    """(what parts.json says, what is wrong with it)."""
    try:
        got = json.loads((paths.home() / FILE).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}, ""
    except (OSError, ValueError, RecursionError) as e:
        return {}, f"{FILE} can't be read, so every part is on: {str(e)[:150]}"
    if not isinstance(got, dict) or any(not isinstance(v, dict) for v in got.values()):
        return {}, f'{FILE} has to look like {{"*": {{"timeline": false}}}}, so every part is on'
    strange = sorted({str(k) for v in got.values() for k in v} - NAMES - {"*"})
    return got, f"{FILE} names parts that there are not: {', '.join(strange)[:150]}" if strange else ""


def switches(who: str | None = None) -> dict[str, bool]:
    """Each part, and whether it is on for this mind."""
    said, _ = _said()
    who = mind() if who is None else who
    out = dict.fromkeys(NAMES, True)
    for pattern in sorted((p for p in said if fnmatch.fnmatchcase(who, p)), key=lambda p: (p == who, len(p))):
        rule = said[pattern]
        if "*" in rule:
            out = dict.fromkeys(NAMES, bool(rule["*"]))
        out |= {k: bool(v) for k, v in rule.items() if k in NAMES}
    return out


def on(name: str) -> bool:
    if name not in NAMES:
        raise KeyError(name)
    try:
        return switches()[name]
    except Exception:  # noqa: BLE001 — a part is never worth a breath
        log.exception("whether %s is on can't be told; it is", name)
        return True


def switch(name: str, to: bool) -> str:
    """Operator's hand on the switch, for the mind in use: its own entry, the narrowest there is, so that it holds whatever else the file says.
    Returns which mind that is, "" for all of them."""
    if name not in NAMES:
        raise KeyError(f"there is no part called {name!r}")
    said, wrong = _said()
    if wrong and not said:
        raise ValueError(wrong)                     # somebody's file, with something in it: it is not written over
    said.setdefault(mind() or "*", {})[name] = to
    from .store import write_json
    write_json(paths.home() / FILE, said)
    return mind()


def trouble() -> str:
    return _said()[1]


def tried(who: str) -> dict | None:
    """The last trial of this mind (scripts/trial.py), or None."""
    try:
        rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((paths.state() / "trials").glob("*.json"))]
        return next((r for r in reversed(rows) if r.get("mind") == who and not r.get("skill")), None)
    except (OSError, ValueError, AttributeError):
        return None
