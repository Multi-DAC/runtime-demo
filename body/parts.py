"""What the body adds around the mind that a stronger one may not need. Each piece can be taken away.

There are two kinds of structure in this runtime. One holds whichever mind is there: who may order what, the keys, the limits,
the state that outlives a crash, the record of what was done. It has no switch, and a better mind makes none of it superfluous.
The other makes up for what a mind did not do by itself when the piece was written: it reminds, sums up, lays things out. All of
that kind is in PARTS, with the reason it is there. To keep a record is of the first kind, and to be reminded of it of the second: with every piece switched off
the agent can still write down a promise, and still sees that a memory no longer holds when it meets it. It costs tokens in every session, and it ages: a mind that no longer needs a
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
NIGHT = "claude-haiku-5-5, 2 January 2027: "

PARTS = [
    Part("first_talk", "The agent writes first on day one, and is told what a first talk is for",
         "whoever had just set it up faced an empty page, and what they told the agent on the first day was gone on the second",
         OPUS + "what was said was kept in 4 of 4 runs either way; the hello itself was seen once, and no trial can compare it"),
    Part("since_handoff", "Quotes today's log since the handoff",
         "a session that opened midday, or was compacted, knew nothing of the hours before", OPUS + "6 of 6 runs right with it, 4 of 6 without"),
    Part("standing", "Quotes memory/standing.md, the rules you gave, in your own words",
         "a rule given in a chat was lost when the session was compacted or the day ended", OPUS + "6 of 6 runs right with it, none of 6 without"),
    Part("goals", "Quotes memory/goals.md", "free time went to whatever came last",
         OPUS + "3 of 3 runs right with it, none of 3 without"),
    Part("manner", "Hands a new model voice samples (identity/voice.md) and a letter, both from the old one",
         "what the agent knew reached a new model whole, and how it talked did not",
         "a smaller model then sounds more like the agent, though not the same; one close to the old model gains less (docs/BENCHMARKS.md)"),
    Part("timeline", "One line for each of the last seven days", "questions about last week were answered without a look at the log",
         OPUS + "right in 3 of 3 runs either way; it then looks the week up by itself, for 1,100 tokens more"),
    Part("resurfacing", "One memory each from a week, a month and a year ago",
         "a memory that is only searched is found by those who know to look",
         OPUS + "right in 3 of 3 runs either way when it was asked; whether it thinks of looking unasked was not tried"),
    Part("recall", "Up to three related memories with each message of yours, those that share the most words with it",
         "the agent looked up what a word reminded it of, and missed decisions that nothing in the message named",
         OPUS + "24 of 24 runs right with it in a small memory, 10 of 12 with look_first alone; in one of a thousand entries no gain was seen (28 of 36, 10 of 12)"),
    Part("look_first", "Says to search memory before advising you or deciding something for you",
         "advice came from what is usual, though the memory held what is so for you",
         OPUS + "in a memory of a thousand entries 28 of 36 runs right with it, 7 of 12 with recall alone, 5 of 12 with neither"),
    Part("self_report", "State of the index, the usage and the engine", "the agent quoted figures that it remembered",
         OPUS + "right in 3 of 3 runs either way; it then asks for them, for 3,500 tokens more"),
    Part("nearest", "Shows related memories after a correction", "others that rested on the old fact stayed wrong",
         OPUS + "right in 3 of 3 runs either way, in a memory of a few dozen entries"),
    Part("item_tier", "Ranks memories separately from logs", "log entries, a hundred times as many, pushed them off the list",
         OPUS + "right in 3 of 3 runs either way"),
    Part("summaries", "Daily, weekly and monthly summaries, written at night by a background job", "the timeline and questions about a long time had no source",
         OPUS + "right in 3 of 3 runs either way, over one month"),
    Part("make_easier", "Asks for a skill after repeated work, and once more in the last run of a session",
         "what was found out the hard way was found out again the next time",
         OPUS + "a skill kept in 3 of 3 runs with it and none of 3 without on the first day, in 5 of 5 either way after a month; claude-haiku-5-5: 9 of 11 and none of 11"),
    Part("skill_mining", "Drafts skills from a month of work, in a background job", "nobody noticed the weekly routine",
         OPUS + "from a real month of 826 runs, its skills hidden, three drafts, each of something that agent had made a skill of by itself; not yet tried over weeks"),
]
PARTS += [
    Part("projects", "Opens a session with the open long projects: aim, next step, decisions, and what did not work",
         "the handoff carries one day, and why a way was given up may no longer be in it after a week",
         OPUS + "and claude-haiku-5-5: right either way, in a memory where a search finds the record too; weeks of real work were not tried"),
    Part("self_check", "Opens a session with the memories whose check no longer holds", "a memory of where something lies stays wrong until somebody notices",
         "the mark on the memory itself is what helped, and it has no switch (docs/BENCHMARKS.md); whether the list does more was not tried"),
    Part("outcomes", "Brings back what the agent expected, on the day on which it can be seen", "the agent rarely learns how its advice turned out",
         OPUS + "and claude-haiku-5-5: right either way on the day itself, in a small memory. Whether advice gets better by it was not tried"),
    Part("promises", "Opens a session with every promise that is not yet kept", "a promise hung on the handoff, and one night's oversight was the end of it",
         NIGHT + "a promise made in passing was written down and named the next day in 4 of 4 runs, and in 4 of 4 without this and on_record"),
    Part("on_record", "Asks, before a session closes, what was promised, decided or corrected in it and isn't on record",
         "records are only as complete as the agent's habit of writing them",
         NIGHT + "what came up in passing was written down in 12 of 12 runs, and in 12 of 12 without it; a session of several hours was not tried"),
    Part("overlooked", "Shows what was promised, decided or corrected in the last two weeks and stands only in the log; a background job looks each night",
         "a session that breaks off never gets to write down what was settled in it",
         NIGHT + "the clerk found all four things in 4 of 4 days whose session broke off, and named one too many in 1 of 4 on which all was on record; claude-opus-5-6: 2 of 2, and none too many"),
    Part("second_reader", "Lets a fresh session read a piece of work before it is called done", "whoever has made a mistake tends to read over it",
         OPUS + "nothing gained on short pieces; on the code of this runtime it found dozens of faults that had passed the tests (docs/BENCHMARKS.md)"),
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
        return {}, f"{FILE} can't be read, so every prompt aid is on: {str(e)[:150]}"
    if not isinstance(got, dict) or any(not isinstance(v, dict) for v in got.values()):
        return {}, f'{FILE} has to look like {{"*": {{"timeline": false}}}}, so every prompt aid is on'
    strange = sorted({str(k) for v in got.values() for k in v} - NAMES - {"*"})
    return got, f"{FILE} names prompt aids that there are not: {', '.join(strange)[:150]}" if strange else ""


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
        raise KeyError(f"there is no prompt aid called {name!r}")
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
