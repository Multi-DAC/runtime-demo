"""Where things stand, worked out from the records when somebody asks.

The handoff says how the one who wrote it saw the day. This is made from what is on record and from nothing else: what holds, what is uncertain, what is owed,
what is expected, and what has changed lately. So it is the same whoever asks, and nobody has to keep it up. The agent can ask for it at any time
(where_things_stand), and a mind that takes over is shown it first, also one that was here before: what it knew is as old as its last day."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from . import checks, lasting, outcomes, overlooked, projects, standing

log = logging.getLogger("body.bearings")
LATELY = timedelta(days=14)
MOST, EACH, WORDS = 6000, 8, 240            # characters of the whole, entries of each kind, and characters of an entry; where one matter is asked for, four times as much and no limit of entries
HOLDS, DECIDED, UNSURE, OWED, AHEAD, CHANGED = "What holds", "What was decided, and stands", "What is uncertain", "What you have promised", "What you expect", "What has changed in the last two weeks"
OF_ONE_KIND = {"decisions": DECIDED, "questions": UNSURE, "promises": OWED, "expectations": AHEAD, "changes": CHANGED}         # in place of a matter: all of one kind
WELL = ("right", "kept")                    # an end that gives no reason to doubt what was made from it


def _items(home: Path) -> dict[str, dict]:
    out = {}
    for p in (home / "memory" / "items").glob("*.json"):
        row = lasting.read(p)
        if isinstance(row.get("content"), str):
            out[str(row.get("id") or p.stem)] = {**row, "id": str(row.get("id") or p.stem)}
    return out


def _projects(home: Path, slug: str) -> tuple[list[tuple[str, dict, bool]], list[str]]:
    """([(name, what it says, whether it is open)], what could not be read). Closed ones only when that one is asked for."""
    some = [(p, True) for p in projects.open_ones(home)] + [(p, False) for p in (home / projects.CLOSED).glob("*.md") if slug and slug in projects.slug(p.stem)]
    out, bad = [], []
    for p, is_open in some:
        try:
            out.append((projects.slug(p.stem), projects.read(p), is_open))
        except Exception as e:  # noqa: BLE001 — somebody may have written anything into it
            log.warning("%s could not be read: %r", p.name, e)
            bad.append(f"Project {p.stem} could not be read ({e}): look into the file")
    return out, bad


def _since(stamp: str, start: str) -> bool:
    return bool(stamp) and str(stamp)[:16].replace("T", " ") >= start


def _reviewed(row: dict) -> str:
    return str(row["reviewed"].get("at") or "") if isinstance(row.get("reviewed"), dict) else ""


def _in_time(row: dict, when: str) -> bool:
    """Whether the record knew of what happened then: it was written later, or somebody has looked at it again since."""
    return str(row.get("created") or row.get("at") or "")[:len(when)] > when or bool(when) and _reviewed(row)[:len(when)] >= when


def gather(home: Path, state: Path, now: datetime, about: str = "") -> dict[str, list[str]]:
    """{heading: its lines}, each list with the most pressing first."""
    today, start = now.date(), f"{now - LATELY:%Y-%m-%d %H:%M}"
    items, slug, word = _items(home), projects.slug(about), about.strip().lower()
    mine, bad = _projects(home, slug if about else "")
    chosen = [p for p in mine if slug and p[0] == slug] or [p for p in mine if slug and slug in p[0]]
    if not chosen and word in OF_ONE_KIND:
        return {k: v if k == OF_ONE_KIND[word] else [] for k, v in gather(home, state, now).items()}
    names, entries = {p[0] for p in chosen}, {e["ref"]: e for _, got, _ in mine for e in got["entries"]}
    news: dict[str, list[dict]] = {}
    for r in sorted(items.values(), key=lambda r: str(r.get("created"))):
        for o in lasting.olds(r):
            news.setdefault(o, []).append(r)
    live = {ref: r for ref, r in items.items() if ref not in news and not r.get("faded")}
    owing, hoping = outcomes.waiting(home, outcomes.PROMISED), outcomes.waiting(home)

    def fits(text: str, row: dict | None = None) -> bool:
        return not about or word in text.lower() or bool(names & set(lasting.links_of(row or {}).get("belongs_to", [])))

    def entry(ref: str) -> dict | None:
        if ref not in entries:                              # in a closed one, or nowhere
            found = projects.find(home, ref)
            entries[ref] = found[1] if found else None
        return entries[ref]

    def ended(ref: str) -> tuple[str, str, bool] | None:
        """(when, how, whether that is a reason to doubt what was made from it) a record came to stand no longer; None while it does."""
        if ref.startswith("prj_"):
            by = (entry(ref) or {}).get("by")
            return (f"{by['day']}T{by['time'] or '00:00'}", f"settled by {by['ref']}", True) if by else None
        if kind := outcomes.kind_of(ref):
            r = lasting.read(home / kind.folder / f"{ref}.json")
            return (str(r.get("settled") or ""), f"settled, as {r['came']}", r["came"] not in WELL) if r.get("came") else None
        if ref in news:
            return str(news[ref][-1].get("created"))[:19], f"corrected by {news[ref][-1]['id']}", True
        r = items.get(ref) or {}
        return (str(r.get("faded_at") or ""), "let go", True) if r.get("faded") else None
    out: dict[str, list[str]] = {k: [] for k in (HOLDS, DECIDED, UNSURE, OWED, AHEAD, CHANGED)}           # each with room of its own: a dozen projects must not hide what was decided
    holds, decided, unsure, owes, expects, changed = out.values()

    rules, decisions, failed = standing.points(standing.read(home)[0]), [], []
    if about:
        holds += [f"Rule of Operator's: {r}" for r in rules if fits(r)]
    elif rules:
        holds.append(f"{len(rules)} rule(s) of Operator's: {standing.FILE.as_posix()}")
    unsure += bad
    for name, got, is_open in mine:
        whole = name in names
        if whole or not about:
            holds.append(f"Project {name}{'' if is_open else ' (closed)'}: {got['goal']}" + (f" Next: {got['next']}" if got["next"] and is_open else ""))
        for e in got["entries"]:
            if not (whole or fits(e["text"])):
                continue
            if not e["by"] and is_open:
                if e["what"] == "decided":
                    decisions.append((f"{e['day']} {e['time']}", len(decisions), f"{name}, decided {projects.line_of(e, WORDS)}"))
                elif e["what"] == "open":
                    unsure.append(f"{name}, open question {projects.line_of(e, WORDS)}")
                elif e["what"] == "failed" and whole:
                    failed.append(f"{name}, tried and did not work {projects.line_of(e, WORDS)}")
            elif e["by"] and _since(f"{e['by']['day']} {e['by']['time']}", start):
                changed.append(f"{e['by']['day']} {name}: {e['ref']} \"{e['text'][:120]}\" was settled: {e['by']['text'][:WORDS]}")
    decided += [line for *_, line in sorted(decisions, reverse=True)]
    holds += failed
    if about:
        holds += [f"{ref} ({str(r.get('created'))[:10]}): {lasting.words_of(r, WORDS)}" for ref, r in sorted(live.items(), key=lambda i: str(i[1].get("created")), reverse=True)
                  if fits(str(r.get("content")), r)]

    # what can't simply be leaned on
    everything = {**live, **{r["id"]: r for r in (*owing, *hoping)}}
    says = lambda ref: lasting.words_of(items[ref], 160) if ref in items else " ".join(str(everything[ref]["what"]).split())[:160] if ref in everything else lasting.says(home, ref, 160)
    against = {tuple(sorted((ref, o))) for ref, r in everything.items() for o in lasting.links_of(r).get("contradicts", []) if not ended(o)}
    for a, b in sorted(against):
        if fits(f"{says(a)} {says(b)}", everything.get(a)) or fits("", everything.get(b)):
            unsure.append(f"Two accounts disagree: {a} \"{says(a)}\" and {b} \"{says(b)}\"")
    for o, rs in news.items():                              # two that don't know of each other: by hand, or from two sessions at the same time
        both = [r for r in rs if r["id"] in live]
        for a, b in zip(both, both[1:]):
            if tuple(sorted((a["id"], b["id"]))) not in against and (a.get("format") or b.get("format")) and max(map(_reviewed, (a, b))) < str(b.get("created"))[:19] and \
                    fits(f"{a['content']} {b['content']}", a):
                unsure.append(f"{o} was corrected twice, and both stand: {a['id']} \"{says(a['id'])}\" and {b['id']} \"{says(b['id'])}\"")
    for ref, r in everything.items():
        for o in lasting.links_of(r).get("derived_from", []):
            if (end := ended(o)) and end[2] and not _in_time(r, end[0]) and fits(str(r.get("content") or r.get("what")), r):
                unsure.append(f"{ref} \"{says(ref)}\" rests on {o}, which was {end[1]} on {end[0][:10]}")
        if ref in live and (until := str(r.get("holds_until") or "")) and until < today.isoformat() and fits(str(r.get("content")), r):
            unsure.append(f"{ref} \"{says(ref)}\" was held to be so until {until}")
    unsure += [f"{r['id']} \"{lasting.words_of(r, 160)}\" no longer holds: {saw}" for r, saw in checks.failing(home, state) if fits(str(r.get("content")), r)]
    unsure += [f"Said, and perhaps not on record: {overlooked.line_of(r)}" for r in overlooked.waiting(home, today) if fits(r["words"])]

    owes += [outcomes.line_of(r, outcomes.PROMISED, today, WORDS) for r in owing if fits(r["what"], r)]
    expects += [outcomes.line_of(r, outcomes.EXPECTED, today, WORDS) for r in hoping if fits(r["what"], r)]

    for kind in outcomes.KINDS:
        changed += [f"{str(r['settled'])[:10]} {'promise' if kind is outcomes.PROMISED else 'expectation'} {r['came']}: {r['what'][:120]} ({str(r.get('happened'))[:160]})"
                    for r in outcomes.all_(home, kind) if r.get("came") and _since(r.get("settled"), start) and fits(r["what"], r)]
    for o, rs in news.items():
        for r in rs:
            if _since(str(r.get("created")), start) and fits(f"{r.get('content')} {(items.get(o) or {}).get('content')}", r):
                why = r.get("correction") if isinstance(r.get("correction"), dict) else {}
                changed.append(f"{str(r.get('created'))[:10]} {o} was corrected{' (' + str(why.get('kind')) + ': ' + str(why.get('why'))[:160] + ')' if why else ''}. Now: {r['id']} {lasting.words_of(r, 200)}")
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
    each = max(map(len, got.values())) if about else EACH
    more = "a longer word in `about` shows fewer, and the files have them all" if about else f"name a project or a word in `about` to see all of it, or one of: {', '.join(OF_ONE_KIND)}"
    while True:
        out = [f"Where things stand{f' with {about.strip()}' if about else ''}, from your records, {now:%Y-%m-%d %H:%M}"]
        for head, lines in got.items():
            if lines:
                out += ["", f"{head}:", *(f"- {ln}" for ln in lines[:each])]
                if len(lines) > each:
                    out.append(f"- and {len(lines) - each} more; {more}")
        text = "\n".join(out)
        if len(text) <= most or each <= 1:
            break
        each = min(each - 1, each * 9 // 10)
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
