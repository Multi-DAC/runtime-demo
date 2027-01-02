"""Where things stand, worked out from the records when somebody asks.

The handoff says how the one who wrote it saw the day. This is made from what is on record and from nothing else: what holds, what is uncertain, what is owed,
what is expected, and what has changed lately. So it is the same whoever asks, and nobody has to keep it up. The agent can ask for it at any time
(where_things_stand), and a mind that takes over is shown it first, also one that was here before: what it knew is as old as its last day."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from . import checks, lasting, outcomes, projects, standing

LATELY = timedelta(days=14)
MOST, EACH, WORDS = 6000, 8, 240            # characters of the whole, entries of each kind, and characters of an entry; of one matter there is four times as much


def _items(home: Path) -> dict[str, dict]:
    out = {}
    for p in (home / "memory" / "items").glob("*.json"):
        try:
            row = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and isinstance(row.get("content"), str):
            out[str(row.get("id") or p.stem)] = {**row, "id": str(row.get("id") or p.stem)}
    return out


def _says(row: dict, most: int = WORDS) -> str:
    """A memory in short. What a stranger may have written doesn't come unasked."""
    if row.get("outside"):
        return "(from outside: open_memory shows it)"
    text = " ".join(str(row.get("content")).split())
    return text[:most] + (" …" if len(text) > most else "")


def _projects(home: Path, slug: str) -> list[tuple[str, dict, bool]]:
    """(name, what it says, whether it is open). Closed ones only when that one is asked for."""
    some = [(p, True) for p in projects.open_ones(home)] + [(p, False) for p in (home / projects.CLOSED).glob("*.md")]
    out = []
    for p, is_open in some:
        try:
            if is_open or slug and slug in p.stem:
                out.append((p.stem, projects.read(p), is_open))
        except OSError:
            continue
    return out


def _since(stamp: str, start: str) -> bool:
    return bool(stamp) and str(stamp)[:16].replace("T", " ") >= start


def gather(home: Path, state: Path, now: datetime, about: str = "") -> dict[str, list[str]]:
    """{heading: its lines}, each list with the most pressing first."""
    today, start = now.date(), f"{now - LATELY:%Y-%m-%d %H:%M}"
    items, slug, word = _items(home), projects.slug(about), about.strip().lower()
    gone = {str(o): r for r in items.values() for o in r.get("supersedes") or []}
    live = {ref: r for ref, r in items.items() if ref not in gone and not r.get("faded")}
    mine = _projects(home, slug) if about else _projects(home, "")
    chosen = [p for p in mine if slug and p[0] == slug] or [p for p in mine if slug and slug in p[0]]
    names = {p[0] for p in chosen}

    def fits(text: str, row: dict | None = None) -> bool:
        return not about or word in text.lower() or bool(names & set(lasting.links_of(row or {}).get("belongs_to", [])))
    out: dict[str, list[str]] = {k: [] for k in ("What holds", "What is uncertain", "What you have promised", "What you expect", "What has changed in the last two weeks")}
    holds, unsure, owes, expects, changed = out.values()

    held, _back = standing.read(home)
    rules = standing.points(held)
    if about:
        holds += [f"Rule of Operator's: {r}" for r in rules if fits(r)]
    elif rules:
        holds.append(f"{len(rules)} rule(s) of Operator's: {standing.FILE.as_posix()}")
    for name, got, is_open in mine:
        whole = name in names
        if whole or not about:
            holds.append(f"Project {name}{'' if is_open else ' (closed)'}: {got['goal']}" + (f" Next: {got['next']}" if got["next"] and is_open else ""))
        for e in got["entries"]:
            if not (whole or fits(e["text"])):
                continue
            if not e["by"] and is_open:
                if e["what"] == "decided":
                    holds.append(f"{name}, decided {projects.line_of(e, WORDS)}")
                elif e["what"] == "open":
                    unsure.append(f"{name}, open question {projects.line_of(e, WORDS)}")
                elif e["what"] == "failed" and whole:
                    holds.append(f"{name}, tried and did not work {projects.line_of(e, WORDS)}")
            elif e["by"] and _since(f"{e['by']['day']} {e['by']['time']}", start):
                changed.append(f"{e['by']['day']} {name}: {e['ref']} \"{e['text'][:120]}\" was settled: {e['by']['text'][:WORDS]}")
    if about:
        holds += [f"{ref} ({str(r.get('created'))[:10]}): {_says(r)}" for ref, r in live.items() if fits(str(r.get("content")), r)]

    # what can't simply be leaned on
    against = {}
    for ref, r in live.items():
        for o in lasting.links_of(r).get("contradicts", []):
            if o in live or not o.startswith("itm_"):
                against[tuple(sorted((ref, o)))] = (ref, o)
    for a, b in against.values():
        if fits(f"{items[a].get('content')} {(items.get(b) or {}).get('content')}", items[a]):
            unsure.append(f"Two accounts disagree: {a} \"{_says(items[a], 160)}\" and {b} \"{_says(items[b], 160) if b in items else ''}\"")
    for ref, r in live.items():
        looked = max(str(r.get("created") or "")[:19], str((r.get("reviewed") or {}).get("at") or ""))
        for o in lasting.links_of(r).get("derived_from", []):
            if o not in live and o in items and fits(str(r.get("content")), r):
                when, why = (str(gone[o].get("created"))[:19], f"corrected by {gone[o]['id']}") if o in gone else (str(items[o].get("faded_at")), "let go")
                if when >= looked:
                    unsure.append(f"{ref} \"{_says(r, 160)}\" rests on {o}, which was {why} on {when[:10]}")
        if (until := str(r.get("holds_until") or "")) and until < today.isoformat() and fits(str(r.get("content")), r):
            unsure.append(f"{ref} \"{_says(r, 160)}\" was held to be so until {until}")
    unsure += [f"{r['id']} \"{_says(r, 160)}\" no longer holds: {saw}" for r, saw in checks.failing(home, state) if fits(str(r.get("content")), r)]

    owes += [outcomes.line_of(r, outcomes.PROMISED, today, WORDS) for r in outcomes.waiting(home, outcomes.PROMISED) if fits(r["what"], r)]
    expects += [outcomes.line_of(r, outcomes.EXPECTED, today, WORDS) for r in outcomes.waiting(home) if fits(r["what"], r)]

    for kind in outcomes.KINDS:
        changed += [f"{str(r['settled'])[:10]} {'promise' if kind is outcomes.PROMISED else 'expectation'} {r['came']}: {r['what'][:120]} ({str(r.get('happened'))[:160]})"
                    for r in outcomes.all_(home, kind) if r.get("came") and _since(r.get("settled"), start) and fits(r["what"], r)]
    for o, r in gone.items():
        if _since(str(r.get("created")), start) and fits(f"{r.get('content')} {(items.get(o) or {}).get('content')}", r):
            why = r.get("correction") if isinstance(r.get("correction"), dict) else {}
            changed.append(f"{str(r.get('created'))[:10]} {o} was corrected{' (' + str(why.get('kind')) + ': ' + str(why.get('why'))[:160] + ')' if why else ''}. Now: {r['id']} {_says(r, 200)}")
    for day, text in _rules_changed(home, now):
        if fits(text):
            changed.append(f"{day} {text[:WORDS]}")
    changed.sort(reverse=True)
    return out


def _rules_changed(home: Path, now: datetime) -> list[tuple[str, str]]:
    """What the body wrote into the daily logs when a rule came or went (body/standing.py)."""
    from .boot import _log_entries
    out = []
    for n in range(LATELY.days + 1):
        day = now.date() - timedelta(days=n)
        try:
            out += [(f"{at:%Y-%m-%d}", text) for at, who, text in _log_entries(home / "memory" / f"{day}.md", day) if who == "body" and text.startswith("a rule of Operator's ")]
        except (OSError, ValueError):
            continue
    return out


def view(home: Path, state: Path, now: datetime | None = None, about: str = "", most: int = 0) -> str:
    """The same as text. What there is no room for is counted, and how to see it is said."""
    now, most = now or datetime.now(), most or MOST * (4 if about else 1)
    got = gather(home, state, now, about)
    each = EACH * 5 if about else EACH
    while True:
        out = [f"Where things stand{f' with {about.strip()}' if about else ''}, from your records, {now:%Y-%m-%d %H:%M}"]
        for head, lines in got.items():
            if lines:
                out += ["", f"{head}:", *(f"- {ln}" for ln in lines[:each])]
                if len(lines) > each:
                    out.append(f"- and {len(lines) - each} more{'' if about else '; name a project or a word in `about` to see all of it'}")
        text = "\n".join(out)
        if len(text) <= most or each <= 1:
            break
        each -= 1
    if not any(got.values()):
        return f"{out[0]}: nothing is on record{' about that' if about else ''}. It knows rules, projects, promises, expectations and memories; search_memory knows the logs too."
    return text


def days_away(state: Path, mind: str, today: date) -> int | None:
    """How many days ago this mind last ran here; None if it never did."""
    from .manner import plain
    from .state import State
    with State(state) as db:
        rows = [r["ended"] for r in db.conn.execute("SELECT model, MAX(ended) ended FROM breaths WHERE model > '' AND ended > '' GROUP BY model") if plain(r["model"]) == plain(mind)]
    return (today - date.fromisoformat(max(rows)[:10])).days if rows else None
