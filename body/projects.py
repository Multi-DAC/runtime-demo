"""The record of work that takes longer than a day.

The handoff carries one day to the next, and is written by somebody who is tired of it: after a week it says what is open, and no longer why the other
way was given up. What gets lost first is what did not work, so it is tried again. Here each piece of long work has one file, memory/projects/<name>.md,
that is added to as things happen and never written anew. A new session gets the short of it, and so does one whose context was compacted.

Nothing is taken out, so a later entry says which earlier one it settles: a decision that is taken back, a question that is answered. What no entry
has settled still stands, however old it is, and that is what a session is shown first.

It is an ordinary file. The agent, or Operator, may write in it by hand; lines under a heading that isn't one of these stay as they are."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import lasting, store
from .lasting import Unfit  # noqa: F401 — what note() raises

log = logging.getLogger("body.projects")
FOLDER = Path("memory") / "projects"
CLOSED = FOLDER / "closed"
HEAD = {"goal": "Goal", "next": "Next"}                            # one line each, the newest stands
LISTS = {"decided": "Decided", "failed": "Tried, and did not work", "open": "Open questions", "done": "Done"}
STANDS = ("decided", "open")                                       # of these a session sees every one that nothing has settled
SHOWN = {"failed": 8, "done": 3}                                   # and of these the newest
BEFORE = "What was next before"                                    # where a Next line goes when another takes its place
NOTHING = "(nothing was set down)"                                 # what stands there for the time before the first one
GOAL_WAS = "The goal changed. It was:"
BEGUN, STAMP = "Begun", "Last written"                             # in the head. The file's own date is that of the last copy, and not of the last word
LINES, WHOLE, MOST = (320, 200, 120), 3000, 7000                   # characters of an entry (fewer where there are many), of a project, and of all of them
ASLEEP = timedelta(days=30)                                        # a project in which nobody has written for so long is only named
AGAIN = lasting.AGAIN                                              # the same words within so long are the same entry, said once more with what it settles
DAY = re.compile(r"\b(\d{4}-\d\d-\d\d)(?: (\d\d:\d\d))?")
ENTRY = re.compile(r"\s*[-*]\s+(?:(\d{4}-\d\d-\d\d)(?: (\d\d:\d\d))?(?: \[(prj_[0-9a-f]{6})\])?: |\[(prj_[0-9a-f]{6})\]:? )?(.*)", re.S)
TAIL = re.compile(r"\s\[((?:from|settles|by) [^\[\]]+)\]$")          # [from Operator, 14 Dec · settles prj_1a2b3c · by claude-opus-5-6]


def slug(name: str) -> str:
    return re.sub(r"[^\w]+", "-", name.strip().lower()).strip("-_")[:60]


# ------------------------------------------------------------------ what a file says
def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def where(folder: Path, name: str) -> Path:
    """The file of the project of this name. Somebody may have made it by hand, and called it Kiln.md."""
    at = folder / f"{name}.md"
    return at if at.is_file() else next((p for p in sorted(folder.glob("*.md")) if slug(p.stem) == name and store.SET_ASIDE not in p.name), at)


def _entry(what: str, line: str, rows: tuple[int, int], project: str) -> dict:
    """`rows`: where in the file it stands, from this line to before that one."""
    day, time, ref, alone, text = ENTRY.match(line).groups()
    ref = ref or alone
    out = {"what": what, "day": day or "", "time": time or "", "from": "", "settles": [], "mind": "", "rows": rows}
    if m := TAIL.search(text):
        said = dict((p.split(" ", 1) + [""])[:2] for p in m[1].split(" · "))
        if set(said) <= {"from", "settles", "by"}:
            text = text[:m.start()]
            out |= {"from": said.get("from", ""), "settles": re.findall(r"prj_[0-9a-f]{6}", said.get("settles", "")), "mind": said.get("by", "")}
    # one from before there were names, or by hand, is called by what it says, and in which project
    return {**out, "text": text.strip(), "ref": ref or "prj_" + hashlib.sha1(f"{project} {line.strip()}".encode()).hexdigest()[:6], "named": bool(ref)}


def read(path: Path) -> dict:
    """{name, goal, next, entries, decided, failed, open, done}. An entry is {ref, what, day, time, text, from, settles, mind, by}: `by` is the later one that
    has settled it, or None. The lists hold the entries of their kind, oldest first."""
    text = _text(path)
    out = {"name": next((ln[2:].strip() for ln in text.split("\n") if ln.startswith("# ")), path.stem), **dict.fromkeys(HEAD, "")}
    lines, now_in, top, fresh = [], "", True, True
    for n, ln in enumerate(text.split("\n")):
        if ln.startswith("## "):
            top, now_in, fresh = False, next((k for k, v in LISTS.items() if v.lower() == ln[3:].strip().lower()), ""), True
        elif top and (m := re.match(r"(Goal|Next): (.+)", ln)):
            out[m[1].lower()] = m[2].strip()
        elif now_in and re.match(r"\s*[-*]\s+\S", ln):
            lines.append([now_in, ln.rstrip(), n, n + 1])
            fresh = False
        elif now_in and re.match(r"\s*[-*]\s*$", ln):              # a point without words: what comes below it is not the end of the one above
            fresh = True
        elif now_in and ln.strip():
            if fresh:
                lines.append([now_in, f"- {ln.strip()}", n, n + 1])
                fresh = False
            else:
                lines[-1][1], lines[-1][3] = f"{lines[-1][1]} {ln.strip()}", n + 1
    project = re.sub(r"-\d{8}-\d{6}$", "", slug(path.stem))                # as it was before it was closed a second time
    entries = [_entry(what, ln, (a, b), project) for what, ln, a, b in lines]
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


def _stamp(day: str, time: str = "") -> datetime | None:
    try:
        return datetime.strptime(f"{day} {time or '00:00'}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def written(path: Path) -> datetime | None:
    """When somebody last wrote in it, by what stands in it. A home that is copied or restored has new files and old words. Only one without any date goes by the file's."""
    try:
        return max(_stamps(_text(path)), default=None) or datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


def _stamps(text: str) -> list[datetime]:
    """The days that stand at the beginning of a line, where they say when it was written; not those of which a line only speaks."""
    begins = [m[1] for ln in text.split("\n") if (m := re.match(rf"((?:(?:{BEGUN}|{STAMP}): |\s*[-*] (?:until )?)\d{{4}}-\d\d-\d\d(?: \d\d:\d\d)?|\d{{4}}-\d\d-\d\d(?: \d\d:\d\d)?(?=: ))", ln))]
    return [at for d, t in DAY.findall("\n".join(begins)) if (at := _stamp(d, t))]


# ------------------------------------------------------------------ writing in it
def _head(text: str, name: str, line: str) -> str:
    rows = text.rstrip("\n").split("\n")
    top = next((n for n, r in enumerate(rows) if r.startswith("## ")), len(rows))                # below it, a line that begins like this is somebody's own
    at = next((n for n, r in reversed(list(enumerate(rows[:top]))) if r.startswith(f"{name}: ")), None)          # the last of them, if somebody has added one: that one is read
    if at is not None:
        rows[at] = f"{name}: {line}"
    else:
        above = ("# ", "Goal: ", "Next: ", f"{BEGUN}: ")
        after = [n for n, r in enumerate(rows[:top]) if r.startswith(above if name == STAMP else above[:3] if name == BEGUN else above[:2])]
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


def _put(text: str, e: dict, *lines: str) -> str:
    """The text with these lines where the entry stood."""
    rows, (a, b) = text.split("\n"), e["rows"]
    return "\n".join([*rows[:a], *lines, *rows[b:]])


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
    if learned_from.strip() and what not in LISTS:                # these are lines without a place of their own for it
        said += f" (from {' '.join(learned_from.split())})"
    f, old = where(home / FOLDER, at), where(home / CLOSED, at)
    f.parent.mkdir(parents=True, exist_ok=True)
    with store.held(f):
        new = not f.exists()
        if new and what == "closed" and old.exists() and _text(old).rstrip().endswith(f": {said}"):                # the same call once more
            return f"{at} is closed already; its record is in {CLOSED.as_posix()}/{old.name}."
        if new and what != "goal":
            have = ", ".join(p.stem for p in open_ones(home)) or "none"
            raise Unfit(f"there is no open project {at!r} (open: {have}). Begin one with what='goal'")
        if new and old.exists():                        # taken up again: with all that is known of it
            lasting.to_change(old)
            old.replace(f)
            new = False
        body, done, beside = f"# {name.strip()}\n" if new else lasting.to_change(f), "", []
        mind = str(lasting.signed().get("mind") or "")
        got = read(f) if not new else {"entries": [], "goal": "", "next": ""}
        ref = lasting.name("prj", f"{now.isoformat()}{said}", lambda r: find(home, r))
        if what in HEAD:
            if (was := got[what]) and was != said:
                earlier = [e["ref"] for e in got["decided"] if e["text"].startswith(GOAL_WAS) and not e["by"] and e["named"]]
                body = _add(body, LISTS["decided"], _line(now, ref, f"{GOAL_WAS} {was}", learned_from, earlier, mind)) if what == "goal" else \
                    _add(body, BEFORE, f"- until {now:%Y-%m-%d %H:%M}: {was}")
            elif not was and what == "next":                # so that it can be told later since when there was one
                body = _add(body, BEFORE, f"- until {now:%Y-%m-%d %H:%M}: {NOTHING}")
            body = _head(body, HEAD[what], said)
            body = _head(body, BEGUN, f"{now:%Y-%m-%d %H:%M}") if new else body
        elif what in LISTS:
            just = lambda e: (at := _stamp(e["day"], e["time"])) and e["time"] and abs(now - at) <= AGAIN
            same = next((e for e in got[what] if e["text"] == said and not e["by"] and e["named"] and just(e)), None) if got["entries"] else None
            had = same["settles"] if same else []
            more = [r for r in re.split(r"[\s,;]+", settles) if r and r not in had]
            if same and not more:                           # the same call once more: its answer got lost on the way
                return f"It is on record already, as {same['ref']}, in {FOLDER.as_posix()}/{f.name}."
            gone = _settled(got, " ".join(more))
            for e in gone:
                body = _with_name(body, e)
            if same and same not in gone:          # the same words again, now with what they settle: the entry is the same
                ref = same["ref"]
                body = _put(body, same, _line(_stamp(same["day"], same["time"]), ref, said, learned_from or same["from"], [*same["settles"], *(e["ref"] for e in gone)], same["mind"] or mind))
            else:
                body = _add(body, LISTS[what], _line(now, ref, said, learned_from, [e["ref"] for e in gone], mind))
            done = f" as {ref}" + "".join(f". It settles {e['ref']}: \"{e['text'][:160]}\"" for e in gone)
            beside = _alike(said, [e for e in got["decided"] if not e["by"] and e not in gone and e["ref"] != ref]) if what == "decided" else []
        else:
            body = f"{body.rstrip()}\n\n## Closed\n\n{now:%Y-%m-%d %H:%M}: {said}\n"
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


def _with_name(text: str, e: dict) -> str:
    """With the name by which it goes written into it: from now on it is called that, also when somebody mends a word in it."""
    if e["named"]:
        return text
    a, b = e["rows"]
    lines = text.split("\n")[a:b]
    return _put(text, e, _named(e, lines[0]), *lines[1:])


def fix_name(home: Path, ref: str) -> None:
    """Something else is about to refer to this entry."""
    if (found := find(home, ref)) and not found[1]["named"]:
        with store.held(found[0]):
            text = lasting.to_change(found[0])
            if e := next((e for e in read(found[0])["entries"] if e["ref"] == ref), None):
                store.put(found[0], _with_name(text, e))


def _named(e: dict, line: str) -> str:
    """The first line of an entry from before there were names, or by hand, with the one by which it goes."""
    if m := re.match(r"(\s*[-*]\s+\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)(: .*)", line):
        return f"{m[1]} [{e['ref']}]{m[2]}"
    m = re.match(r"(\s*[-*]\s+)?(.*)", line)
    return f"{m[1] or '- '}[{e['ref']}]: {m[2].strip()}"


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
        try:
            if ago > ASLEEP:
                n = sum(not e["by"] for k in STANDS for e in read(p)[k])
                idle.append(f"{p.stem} ({ago.days} d{f', {n} decision(s) and question(s) stand' if n else ''})")
                continue
            text = in_short(p, min(WHOLE, MOST // max(awake, 1)))          # with many, little more than the aim and the next step of each
        except Exception as e:  # noqa: BLE001 — somebody may have written anything into it; that must not cost the others
            log.warning("%s could not be read: %r", p.name, e)
            text = f"(could not be read: {e}; look into the file)"
        out += [f"### {p.stem} ({FOLDER.as_posix()}/{p.name}, last written {'today' if ago.days < 1 else f'{ago.days} d ago'})", text]
    if not out and not idle:
        return []
    return ["## Your open projects", *out, *([f"Not shown, with the days since they were written in: {', '.join(idle)}. where_things_stand shows one by its name."] if idle else []),
            "Add to a record as things happen, with project_note: above all what was decided, and what was tried and did not work. What no longer stands, settle with the next entry."]


# ------------------------------------------------------------------ for the index
def _endings(text: str) -> list[tuple[str, str, str]]:
    """(day, time, how it ended) for each time at which it was closed; one that was taken up again has several."""
    out, now_in = [], False
    for ln in text.split("\n"):
        if ln.startswith("## "):
            now_in, fresh = ln[3:].strip().lower() == "closed", True
        elif now_in and (m := re.match(r"(\d{4}-\d\d-\d\d)(?: (\d\d:\d\d))?: (.+)", ln)):
            out.append((m[1], m[2] or "", m[3].strip()))
            fresh = False
        elif now_in and ln.strip():
            if fresh:
                out.append(("", "", ln.strip()))
                fresh = False
            else:
                out[-1] = (*out[-1][:2], f"{out[-1][2]} {ln.strip()}")
    return out


def _nexts(text: str) -> list[tuple[str, str, str]]:
    """(until which day, and what time, what was next) as they stand in the file."""
    below = re.split(rf"^## {re.escape(BEFORE)}\s*$", text, maxsplit=1, flags=re.M)[1:]
    part = re.split(r"^## ", below[0], maxsplit=1, flags=re.M)[0] if below else ""
    return [m.groups(default="") for m in re.finditer(r"^\s*[-*] until (\d{4}-\d\d-\d\d)(?: (\d\d:\d\d))?: (.+)$", part, re.M)]


def rows(path: Path) -> list[dict]:
    """Each thing that the file says, by itself and with its own day, so that a search finds the one decision and not a page that holds it, and a look at an
    earlier day finds the aim and the next step of that day."""
    got, text, w = read(path), _text(path), written(path)
    base, ends = f"{FOLDER.as_posix()}/{'closed/' if path.parent.name == CLOSED.name else ''}{path.name}", _endings(text)
    closed = path.parent.name == CLOSED.name
    name = f"Project {got['name']}" + (f" (closed{' on ' + ends[-1][0] if ends and ends[-1][0] else ''})" if closed else "")
    last, first = ((f"{t:%Y-%m-%d}", f"{t:%H:%M}") if t else ("", "") for t in (w, min(_stamps(text), default=w)))
    row = lambda ref, at, kind, said, settles=(): {"ref": ref, "day": at[0], "time": f"{at[1]}:00" if at[1] else "", "kind": kind, "text": f"{name}{said}", "settles": list(settles)}
    out, since, before = [], first, []
    for n, e in enumerate(e for e in got["decided"] if e["text"].startswith(GOAL_WAS)):
        out.append(row(f"{base}#goal.{n}", since, "project goal", f". Its goal then: {e['text'][len(GOAL_WAS):].strip()}", before))
        since, before = (e["day"], e["time"]), [out[-1]["ref"]]
    out.append(row(base, since, "project", f". Goal: {got['goal']}", before))
    since, before = None, []
    for n, (day, time, said) in enumerate(_nexts(text)):
        if said != NOTHING:
            out.append(row(f"{base}#next.{n}", since or (day, time), "project next", f", what was next then: {said}", before))
            before = [out[-1]["ref"]]
        since = (day, time)
    if got["next"]:                                                          # without a line that says since when, it is as old as the last word at most
        out.append(row(f"{base}#next", since or last, "project next", f", {'what was next at the end' if closed else 'next'}: {got['next']}", before))
    for n, (day, time, said) in enumerate(ends):
        again = "" if closed and n == len(ends) - 1 else ", and taken up again since"
        out.append(row(f"{base}#closed.{n}", (day, time) if day else last, "project closed", f" was closed{again}: {said}"))
    words = {"decided": "decided", "failed": "tried, and did not work", "open": "open question", "done": "done"}
    return out + [row(e["ref"], (e["day"], e["time"]), f"project {e['what']}", f", {words[e['what']]}: {e['text']}" + (f" (from {e['from']})" if e["from"] else ""), e["settles"])
                  for e in got["entries"]]
