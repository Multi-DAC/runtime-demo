"""What was said and is not on record.

A promise, a decision or a correction lives on only if somebody wrote it down, and the one who should have may have been cut off: by a limit, by a power cut, by a day
that was too long. The clerk reads each day's log anyway, to sum it up. So it is asked what in it was promised, decided or corrected and stands nowhere else.

It writes none of it down. What it names has to stand in the log word for word, and what it says is Operator's has to be in a message of theirs; the rest is dropped.
What is left is shown to the agent, who knows what was meant, as the words themselves and not as what the clerk made of them. One that was answered never comes again.

That a nightly pass should look for promises that were made in passing, and only ever offer them, is an idea of Nekyia Labs (Teiresias, Apache-2.0); none of their
code is used here."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from . import lasting, outcomes, projects, standing
from .lasting import Unfit
from .state import State, sentence, straight
from .store import changing, read_json

FILE = Path("memory") / "overlooked.json"
KINDS = {"PROMISE": "a promise", "DECISION": "a decision", "RULE": "a rule", "CORRECTION": "a correction", "FAILED": "something that did not work"}
ANSWERS = ("recorded", "not needed")
A_DAY, SHOWN, DAYS = 5, 6, 14               # so many from one day, so many in an orientation, and for so long
LEAST, MOST = 12, 400                       # characters of what may be quoted
RECORDS = 6000                              # characters of what is on record that the clerk is given

ASK = """

Then look through the log once more, for what Agent would need to have on record and has not. Of these kinds:
PROMISE: Agent said that it would do something later. Not what it did in the same talk or later that day, not what a schedule does, and not a yes to a rule or a decision.
DECISION: something was settled for longer than that day. Not a choice of the moment.
RULE: Operator said how something is to be done from now on.
CORRECTION: Operator said that something Agent held to be so is not so, or is so no longer.
FAILED: a way was tried in some longer work, and did not work.

This is on record already, in whatever words:
{records}

When the summary is written, reply with nothing but one line for each thing that is missing from that list, the weightiest first, {most} at most:
KIND | HH:MM:SS | the words
The time is that of the log entry. The words are one sentence of that entry, copied exactly as it stands. If nothing is missing, as on most days, reply only: none"""

_LINE = re.compile(rf"^\W*({'|'.join(KINDS)})\W*\|\s*(\d\d:\d\d:\d\d)\s*\|\s*(.+?)\s*$", re.M)
SPOKE = {"Operator": "Operator", **dict.fromkeys(("Agent", "Agent (message)", "Agent (voice)"), "Agent")}          # as the log names them; what a tool notes there is nobody's word
plain = lambda t: straight(" ".join(str(t).split()))


def _all(home: Path) -> list[dict]:
    got = read_json(home / FILE, [])
    return [r for r in got if isinstance(r, dict) and r.get("id") and r.get("words")] if isinstance(got, list) else []


def _records(home: Path, day: date) -> list[str]:
    """What was written down from that day on, and what stood before it of the kinds that are asked for."""
    start, out = day.isoformat(), []
    for p in (home / "memory" / "items").glob("*.json"):
        r = lasting.read(p)
        if str(r.get("created")) >= start and r.get("content"):
            out.append((str(r["created"]), f"a memory: {lasting.words_of(r)}"))
    for kind in outcomes.KINDS:
        out += [(str(r.get("at")), f"{'a promise' if kind is outcomes.PROMISED else 'an expectation'}: {r['what'][:240]}") for r in outcomes.all_(home, kind) if str(r.get("at")) >= start or not r.get("came")]
    for p in projects.open_ones(home):
        try:
            got = projects.read(p)
        except Exception:  # noqa: BLE001 — somebody may have written anything into it
            continue
        out += [(f"{e['day']}T{e['time']}", f"{p.stem}, {projects.HEAD.get(e['what'], e['what'])}: {e['text'][:240]}") for e in got["entries"] if e["day"] >= start or not e["by"]]
        out.append((start, f"{p.stem}, next: {got['next'][:240]}"))
    out += [("9", f"a rule: {r[:240]}") for r in standing.points(standing.read(home)[0])]
    return [text for _, text in sorted(out, reverse=True)]


def question(home: Path, day: date) -> str:
    """What the clerk is asked beside the summary."""
    rows, n = [], 0
    for r in _records(home, day):
        if (n := n + len(r) + 3) > RECORDS:
            break
        rows.append(f"- {' '.join(r.split())}")
    return ASK.format(records="\n".join(rows) or "(nothing)", most=A_DAY)


def take(home: Path, state: Path, day: date, answer: str, now: datetime) -> list[dict]:
    """Keep what the clerk named and the log bears out. Returns what is new."""
    from .boot import _log_entries
    said: dict[str, list[tuple[str, str]]] = {}                # several may have come within one second
    for at, who, text in _log_entries(home / "memory" / f"{day}.md", day):
        if who in SPOKE:
            said.setdefault(f"{at:%H:%M:%S}", []).append((SPOKE[who], " ".join(text.split())))
    fit = []
    for kind, at, words in _LINE.findall(answer):
        words, may = plain(words).strip('"')[:MOST], {"PROMISE": ("Agent",), "RULE": ("Operator",), "CORRECTION": ("Operator",)}.get(kind, ("Agent", "Operator"))
        found = next(((who, text, m) for who, text in said.get(at, []) if who in may and (m := re.search(re.escape(words), straight(text), re.I))), None) if len(words) >= LEAST else None
        if not found:
            continue
        who, text, m = found
        words = sentence(text, *m.span())                     # the whole of it: "delete the backups" may stand in "don't delete the backups"
        if who == "Operator":                                # what they passed on from somebody else stands in the log as well
            with State(state) as db:
                own = db.wrote(words, of=text) or db.wrote(m[0], of=text)
            if not own:
                continue
            words = own["words"]
        fit.append({"day": day.isoformat(), "time": at, "who": who, "kind": kind.lower(), "words": words})
    new = []
    if fit:
        with changing(home / FILE, []) as rows:
            had = {plain(r.get("words")).lower() for r in rows if isinstance(r, dict)}
            for r in fit[:A_DAY]:
                if (key := plain(r["words"]).lower()) not in had:
                    had.add(key)
                    ref = lasting.name("ovl", f"{r['day']}{r['time']}{r['words']}", lambda n: any(x.get("id") == n for x in rows if isinstance(x, dict)))
                    new.append({"id": ref, **r, "found": now.isoformat(timespec="minutes")})
            rows += new
    return new


def waiting(home: Path, today: date) -> list[dict]:
    """Those that nobody has answered yet, the newest first. After a while one is no longer brought up; it stays in the file."""
    return [r for r in reversed(_all(home)) if not r.get("answer") and str(r.get("day")) >= (today - timedelta(days=DAYS)).isoformat()]


def line_of(r: dict) -> str:
    return f"{r['id']}, {KINDS.get(str(r.get('kind')).upper(), 'something')}? {'You' if r.get('who') == 'Agent' else 'Operator'} on {r.get('day')} at {str(r.get('time'))[:5]}: \"{r['words']}\""


def orientation(home: Path, today: date) -> list[str]:
    rows = waiting(home, today)
    if not rows:
        return []
    return ["## Said, and perhaps not on record", *(f"- {line_of(r)}" for r in rows[:SHOWN]), *([f"- and {len(rows) - SHOWN} more, in {FILE.as_posix()}"] if len(rows) > SHOWN else []),
            "A clerk found these in the log. It may be wrong, and you may have had your reasons. What is to last, write down where it belongs (promise, project_note, remember, memory/standing.md); "
            f"then `settle` each one as {' or as '.join(f'`{a}`' for a in ANSWERS)}."]


def settle(home: Path, ref: str, answer: str, why: str, now: datetime) -> dict:
    answer = answer.strip().lower()
    if answer not in ANSWERS:
        raise Unfit(f"`came` is one of: {', '.join(ANSWERS)}")
    with changing(home / FILE, []) as rows:
        row = next((r for r in rows if isinstance(r, dict) and r.get("id") == ref), None)
        if not row:
            raise Unfit(f"there is no {ref!r}")
        row |= {"answer": answer, "answered": now.isoformat(timespec="minutes"), **({"why": " ".join(why.split())[:400]} if why.strip() else {})}
        return dict(row)
