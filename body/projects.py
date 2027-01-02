"""The record of work that takes longer than a day.

The handoff carries one day to the next, and is written by somebody who is tired of it: after a week it says what is open, and no longer why the other
way was given up. What gets lost first is what did not work, so it is tried again. Here each piece of long work has one file, memory/projects/<name>.md,
that is added to as things happen and never written anew. A new session gets the short of it, and so does one whose context was compacted.

Nothing is taken out, so a later entry says which earlier one it settles: a decision that is taken back, a question that is answered. What no entry
has settled still stands, however old it is, and that is what a session is shown first.

It is an ordinary file. The agent, or Operator, may write in it by hand; lines under a heading that isn't one of these stay as they are."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import lasting, store
from .lasting import Unfit  # noqa: F401 — what note() raises

FOLDER = Path("memory") / "projects"
CLOSED = FOLDER / "closed"
HEAD = {"goal": "Goal", "next": "Next"}                            # one line each, the newest stands
LISTS = {"decided": "Decided", "failed": "Tried, and did not work", "open": "Open questions", "done": "Done"}
STANDS = ("decided", "open")                                       # of these a session sees every one that nothing has settled
SHOWN = {"failed": 8, "done": 3}                                   # and of these the newest
BEFORE = "What was next before"                                    # where a Next line goes when another takes its place
GOAL_WAS = "The goal changed. It was:"
STAMP = "Last written"                                             # in the head. The file's own date is that of the last copy, and not of the last word
LINES, WHOLE, MOST = (320, 200, 120), 3000, 7000                   # characters of an entry (fewer where there are many), of a project, and of all of them
ASLEEP = timedelta(days=30)                                        # a project in which nobody has written for so long is only named
DAY = re.compile(r"\b(\d{4}-\d\d-\d\d)(?: (\d\d:\d\d))?")
ENTRY = re.compile(r"\s*[-*]\s+(?:(\d{4}-\d\d-\d\d)(?: (\d\d:\d\d))?(?: \[(prj_[0-9a-f]{6})\])?: )?(.*)", re.S)
TAIL = re.compile(r"\s\[((?:from|settles|by) [^\[\]]+)\]$")          # [from Operator, 14 Dec · settles prj_1a2b3c · by claude-opus-5-6]


def slug(name: str) -> str:
    return re.sub(r"[^\w]+", "-", name.strip().lower()).strip("-_")[:60]


# ------------------------------------------------------------------ what a file says
def _entry(what: str, line: str) -> dict:
    day, time, ref, text = ENTRY.match(line).groups()
    out = {"what": what, "day": day or "", "time": time or "", "from": "", "settles": [], "mind": "", "line": line}
    if m := TAIL.search(text):
        said = dict((p.split(" ", 1) + [""])[:2] for p in m[1].split(" · "))
        if set(said) <= {"from", "settles", "by"}:
            text = text[:m.start()]
            out |= {"from": said.get("from", ""), "settles": re.findall(r"prj_[0-9a-f]{6}", said.get("settles", "")), "mind": said.get("by", "")}
    # one from before there were names, or by hand, is called by what it says
    return {**out, "text": text.strip(), "ref": ref or "prj_" + hashlib.sha1(line.strip().encode()).hexdigest()[:6], "named": bool(ref)}


def read(path: Path) -> dict:
    """{name, goal, next, entries, decided, failed, open, done}. An entry is {ref, what, day, time, text, from, settles, mind, by}: `by` is the later one that
    has settled it, or None. The lists hold the entries of their kind, oldest first."""
    text = path.read_text(encoding="utf-8", errors="replace")
    out = {"name": next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), path.stem), **dict.fromkeys(HEAD, "")}
    lines, now_in, top = [], "", True
    for ln in text.splitlines():
        if ln.startswith("## "):
            top, now_in = False, next((k for k, v in LISTS.items() if v.lower() == ln[3:].strip().lower()), "")
        elif top and (m := re.match(r"(Goal|Next): (.+)", ln)):
            out[m[1].lower()] = m[2].strip()
        elif now_in and re.match(r"\s*[-*] ", ln):
            lines.append([now_in, ln.rstrip()])
        elif now_in and ln.strip() and lines and lines[-1][0] == now_in:
            lines[-1][1] += " " + ln.strip()
    entries = [_entry(what, ln) for what, ln in lines]
    by = {ref: e for e in entries for ref in e["settles"] if ref != e["ref"]}
    for e in entries:
        e["by"] = by.get(e["ref"])
    return {**out, "entries": entries, **{k: [e for e in entries if e["what"] == k] for k in LISTS}}


def find(home: Path, ref: str) -> tuple[Path, dict] | None:
    """(the file, the entry) of this name, wherever it stands."""
    for p in (*(home / FOLDER).glob("*.md"), *(home / CLOSED).glob("*.md")):
        try:
            if e := next((e for e in read(p)["entries"] if e["ref"] == ref), None):
                return p, e
        except OSError:
            continue
    return None


def written(path: Path) -> datetime | None:
    """When somebody last wrote in it, by what stands in it. A home that is copied or restored has new files and old words. Only one without any date goes by the file's."""
    try:
        said = [f"{d} {t or '00:00'}" for d, t in DAY.findall("\n".join(_dated(path.read_text(encoding="utf-8", errors="replace"))))]
        stamps = []
        for s in said:
            try:
                stamps.append(datetime.strptime(s, "%Y-%m-%d %H:%M"))
            except ValueError:
                continue
        return max(stamps) if stamps else datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


def _dated(text: str) -> list[str]:
    """The beginnings of the lines that carry the day on which they were written, and no day of which they only speak."""
    return [m[1] for ln in text.splitlines() if (m := re.match(rf"((?:{STAMP}: |\s*[-*] (?:until )?)\d{{4}}-\d\d-\d\d(?: \d\d:\d\d)?|\d{{4}}-\d\d-\d\d(?=: ))", ln))]


# ------------------------------------------------------------------ writing in it
def _head(text: str, name: str, line: str) -> str:
    rows = text.rstrip("\n").split("\n")
    top = next((n for n, r in enumerate(rows) if r.startswith("## ")), len(rows))                # below it, a line that begins like this is somebody's own
    at = next((n for n, r in enumerate(rows[:top]) if r.startswith(f"{name}: ")), None)
    if at is not None:
        rows[at] = f"{name}: {line}"
    else:
        after = [n for n, r in enumerate(rows[:top]) if re.match("# |Goal: |Next: " if name == STAMP else "# |Goal: ", r)]
        rows.insert(max(after, default=-1) + 1, f"{name}: {line}")
    return "\n".join(rows) + "\n"


def _add(text: str, title: str, line: str) -> str:
    rows, title = text.rstrip("\n").split("\n"), f"## {title}"
    if title not in rows:
        rows += ["", title]
    end = next((n for n, r in enumerate(rows) if n > rows.index(title) and r.startswith("## ")), len(rows))
    while rows[end - 1] == "" and end - 1 > rows.index(title):
        end -= 1
    rows.insert(end, line)
    return "\n".join(rows) + "\n"


def _line(now: datetime, ref: str, text: str, source: str, settles: list[str], mind: str) -> str:
    clean = lambda s: " ".join(s.split()).replace("[", "(").replace("]", ")").replace(" · ", ", ")
    tail = [f"{k} {v}" for k, v in (("from", clean(source)), ("settles", ", ".join(settles)), ("by", clean(mind))) if v]
    return f"- {now:%Y-%m-%d %H:%M} [{ref}]: {text}" + (f" [{' · '.join(tail)}]" if tail else "")


def _settled(got: dict, said: str) -> list[dict]:
    """The entries that are named, each of which still has to stand. Raises Unfit."""
    have, out = {e["ref"]: e for e in got["entries"]}, []
    for ref in filter(None, re.split(r"[\s,;]+", said)):
        e = have.get(ref)
        if not e:
            raise Unfit(f"there is no entry {ref!r} in this project; its open ones: {', '.join(e['ref'] for e in got['entries'] if e['what'] in STANDS and not e['by']) or 'none'}")
        if e["by"]:
            raise Unfit(f"{ref} was settled before, by {e['by']['ref']} of {e['by']['day']}: \"{e['by']['text'][:200]}\". Settle that one, if it is what no longer stands")
        out.append(e)
    return out


def _alike(text: str, others: list[dict]) -> list[dict]:
    """Those that share at least two of its longer words, the nearest first."""
    words = lambda t: {w[:6] for w in re.findall(r"\w{4,}", t.lower())}
    mine = words(text)
    return [e for n, e in sorted(((len(mine & words(e["text"])), e) for e in others), key=lambda r: -r[0]) if n >= 2][:3]


def note(home: Path, name: str, what: str, text: str, now: datetime | None = None, learned_from: str = "", settles: str = "") -> str:
    """Add to a project's record. Returns what was done, in words."""
    now, what, at, said = now or datetime.now(), what.strip().lower(), slug(name), " ".join(text.split())
    if not at:
        raise Unfit("the project needs a name")
    if what not in (*HEAD, *LISTS, "closed"):
        raise Unfit(f"`what` is one of: {', '.join((*HEAD, *LISTS))}, closed")
    if not said:
        raise Unfit("there is nothing to write down")
    if what == "decided" and not learned_from.strip():
        raise Unfit("say in `learned_from` who decided it, or what it rests on: 'Operator, today', 'my own choice, after the test of 03-14'")
    if settles.strip() and what not in LISTS:
        raise Unfit(f"only an entry can settle another: {', '.join(LISTS)}")
    f, old = home / FOLDER / f"{at}.md", home / CLOSED / f"{at}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    with store.held(f):
        new = not f.exists()
        if new and what != "goal":
            have = ", ".join(p.stem for p in open_ones(home)) or "none"
            raise Unfit(f"there is no open project {at!r} (open: {have}). Begin one with what='goal'")
        if new and old.exists():                        # taken up again: with all that is known of it
            old.replace(f)
            new = False
        body, done, beside = f"# {name.strip()}\n" if new else f.read_text(encoding="utf-8"), "", []
        mind = str(lasting.signed().get("mind") or "")
        got = read(f) if not new else {"entries": [], "goal": "", "next": ""}
        ref = _free("prj_" + hashlib.sha1(f"{now.isoformat()}{said}".encode()).hexdigest()[:6], got)
        if what in HEAD:
            if (was := got[what]) and was != said:
                earlier = [e["ref"] for e in got["decided"] if e["text"].startswith(GOAL_WAS) and not e["by"] and e["named"]]
                body = _add(body, LISTS["decided"], _line(now, ref, f"{GOAL_WAS} {was}", learned_from, earlier, mind)) if what == "goal" else \
                    _add(body, BEFORE, f"- until {now:%Y-%m-%d %H:%M}: {was}")
            body = _head(body, HEAD[what], said)
        elif what in LISTS:
            gone = _settled(got, settles)
            for e in gone:
                if not e["named"]:                          # from now on it is called that, also when somebody mends a word in it
                    body = body.replace(e["line"], _named(e), 1)
            same = next((e for e in got[what] if e["text"] == said and not e["by"] and e["named"]), None) if got["entries"] else None
            if same and gone and same not in gone:          # the same words again, now with what they settle: the entry is the same
                ref = same["ref"]
                body = body.replace(same["line"], _line(_when(same, now), ref, said, learned_from or same["from"], [*same["settles"], *(e["ref"] for e in gone)], same["mind"] or mind), 1)
            else:
                body = _add(body, LISTS[what], _line(now, ref, said, learned_from, [e["ref"] for e in gone], mind))
            done = f" as {ref}" + "".join(f". It settles {e['ref']}: \"{e['text'][:160]}\"" for e in gone)
            beside = _alike(said, [e for e in got["decided"] if not e["by"] and e not in gone and e["ref"] != ref]) if what == "decided" else []
        else:
            body = f"{body.rstrip()}\n\n## Closed\n\n{now:%Y-%m-%d}: {said}\n"
        store.put(f, _head(body, STAMP, f"{now:%Y-%m-%d %H:%M}"))
        if what == "closed":
            old.parent.mkdir(parents=True, exist_ok=True)
            if old.exists():                            # somebody has made the open one by hand, beside a closed one of that name
                old = old.with_name(f"{at}-{now:%Y%m%d-%H%M%S}.md")
            f.replace(old)
            left = [e for k in STANDS[1:] for e in got[k] if not e["by"]]
            return (f"{at} is closed; its record is in {CLOSED.as_posix()}/{old.name}. If some of it will come back in other work, keep that as a skill or a memory."
                    + (f" {len(left)} question(s) in it were never answered." if left else ""))
    return (f"Written down in {FOLDER.as_posix()}/{at}.md{done}" + (", which begins with this." if new else ".")
            + ("\nThese still stand beside it. If it takes the place of one, call this again with the same words and `settles`:\n"
               + "\n".join(f"- {e['ref']} ({e['day']}): {e['text'][:200]}" for e in beside) if beside else ""))


def _free(ref: str, got: dict) -> str:
    have = {e["ref"] for e in got["entries"]}
    while ref in have:
        ref = f"prj_{(int(ref[4:], 16) + 1) % 0x1000000:06x}"
    return ref


def _when(e: dict, now: datetime) -> datetime:
    return datetime.strptime(f"{e['day']} {e['time']}", "%Y-%m-%d %H:%M") if e["day"] and e["time"] else now


def _named(e: dict) -> str:
    """The line of an entry from before there were names, with the one by which it goes."""
    m = re.match(r"(\s*[-*]\s+\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)(: .*)", e["line"], re.S)
    return f"{m[1]} [{e['ref']}]{m[2]}" if m else e["line"]


# ------------------------------------------------------------------ what is shown of it
def open_ones(home: Path) -> list[Path]:
    """The open ones, the one that was last written in first."""
    rows = [(w, p) for p in (home / FOLDER).glob("*.md") if store.SET_ASIDE not in p.name and (w := written(p))]
    return [p for _, p in sorted(rows, reverse=True)]


def line_of(e: dict, most: int = LINES[0]) -> str:
    """An entry as the agent sees it: with the name by which a later one can settle it, and where it is from."""
    text = e["text"] if len(e["text"]) <= most else e["text"][:most] + " …"
    return f"{e['day'] + ' ' if e['day'] else ''}[{e['ref']}] {text}" + (f" (from {e['from'][:80]})" if e["from"] else "")


def in_short(path: Path, most: int = WHOLE) -> str:
    """What a session needs to go on with it: every decision and question that still stands, and the newest of what failed and what is done. Where that is too
    much the lines are cut shorter, then what is done and what failed gives way, and what still stands only at the very last; it says so then."""
    got = read(path)
    stand = {k: [e for e in got[k] if not e["by"]] for k in LISTS}
    shown = {k: stand[k][-SHOWN[k]:] if k in SHOWN else list(stand[k]) for k in LISTS}

    def text(cap: int) -> str:
        out = [f"{HEAD[k]}: {got[k][:cap]}{' …' if len(got[k]) > cap else ''}" for k in HEAD if got[k]]
        for k, title in LISTS.items():
            n, m = len(stand[k]), len(shown[k])
            if n and not m:
                out.append(f"{title}: {n} in the file")
            elif m:
                less = "" if m == n else f" (the last {m} of {n}{', and all of them stand: where_things_stand shows the others' if k in STANDS else ''})"
                out += [f"{title}{less}:", *(f"- {line_of(e, cap)}" for e in shown[k])]
        if back := sum(bool(e["by"]) for e in got["decided"]):
            out.append(f"{back} decision(s) were taken back since; search_memory and the file have them.")
        return "\n".join(out)
    for cap in LINES:
        if len(text(cap)) <= most:
            return text(cap)
    for group in (("done", "failed"), STANDS):
        while len(text(LINES[-1])) > most and any(shown[k] for k in group):
            max((shown[k] for k in group), key=lambda rows: sum(len(e["text"]) for e in rows)).pop(0)
    return text(LINES[-1])


def orientation(home: Path, now: datetime) -> list[str]:
    """The open projects, for a session that opens or was compacted."""
    out, idle = [], []
    here = [(p, now - w) for p in open_ones(home) if (w := written(p))]
    awake = sum(ago <= ASLEEP for _, ago in here)
    for p, ago in here:
        if ago > ASLEEP:
            idle.append(f"{p.stem} ({ago.days} d)")
            continue
        try:
            text = in_short(p, min(WHOLE, MOST // max(awake, 1)))          # with many, little more than the aim and the next step of each
        except OSError:
            continue
        out += [f"### {p.stem} ({FOLDER.as_posix()}/{p.name}, last written {'today' if ago.days < 1 else f'{ago.days} d ago'})", text]
    if not out and not idle:
        return []
    return ["## Your open projects", *out, *([f"Not shown, with the days since they were written in: {', '.join(idle)}."] if idle else []),
            "Add to a record as things happen, with project_note: above all what was decided, and what was tried and did not work. What no longer stands, settle with the next entry."]


# ------------------------------------------------------------------ for the index
def rows(path: Path) -> list[dict]:
    """Each thing that the file says, by itself and with its own day, so that a search finds the one decision and not a page that holds it."""
    got, w = read(path), written(path)
    closed = path.parent.name == CLOSED.name
    name = f"Project {got['name']}{' (closed)' if closed else ''}"
    m = re.search(r"^## Closed\n+(?:.*\n+)*?(\d{4}-\d\d-\d\d): (.+)$", path.read_text(encoding="utf-8", errors="replace"), re.M)
    head = {"ref": f"{FOLDER.as_posix()}/{'closed/' if closed else ''}{path.name}", "day": f"{w:%Y-%m-%d}" if w else "", "time": "", "kind": "project",
            "text": f"{name}. Goal: {got['goal']}" + (f" Next: {got['next']}" if got["next"] else "") + (f" Closed {m[1]}: {m[2]}" if m else ""), "settles": []}
    words = {"decided": "decided", "failed": "tried, and did not work", "open": "open question", "done": "done"}
    return [head, *({"ref": e["ref"], "day": e["day"], "time": f"{e['time']}:00" if e["time"] else "", "kind": f"project {e['what']}", "settles": e["settles"],
                     "text": f"{name}, {words[e['what']]}: {e['text']}" + (f" (from {e['from']})" if e["from"] else "")} for e in got["entries"])]
