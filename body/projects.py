"""The record of work that takes longer than a day.

The handoff carries one day to the next, and is written by somebody who is tired of it: after a week it says what is open, and no longer why the other
way was given up. What gets lost first is what did not work, so it is tried again. Here each piece of long work has one file, memory/projects/<name>.md,
that is added to as things happen and never written anew. A new session gets the short of it, and so does one whose context was compacted.

It is an ordinary file. The agent, or Operator, may write in it by hand; lines under a heading that isn't one of these stay as they are."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from . import store

FOLDER = Path("memory") / "projects"
CLOSED = FOLDER / "closed"
HEAD = {"goal": "Goal", "next": "Next"}                            # one line each, the newest stands
LISTS = {"decided": "Decided", "failed": "Tried, and did not work", "open": "Open questions", "done": "Done"}
SHOWN = {"decided": 8, "failed": 8, "open": 4, "done": 3}          # the newest of each that a session opens with
BEFORE = "What was next before"                                    # where a Next line goes when another takes its place
LINE, WHOLE, MOST, LEAST = 320, 3000, 7000, 900                    # characters of an entry, of a project, of all of them, and of one among many
ASLEEP = timedelta(days=30)                                        # a project that nobody has touched for so long is only named


class Unfit(ValueError):
    pass


def slug(name: str) -> str:
    return re.sub(r"[^\w]+", "-", name.strip().lower()).strip("-_")[:60]


def _put_in(text: str, what: str, line: str) -> str:
    rows = text.rstrip("\n").split("\n")
    if what in HEAD:
        top = next((n for n, r in enumerate(rows) if r.startswith("## ")), len(rows))                # below it, a line that begins like this is somebody's own
        at = next((n for n, r in enumerate(rows[:top]) if r.startswith(f"{HEAD[what]}: ")), None)
        if at is not None:
            rows[at] = f"{HEAD[what]}: {line}"
        else:
            goal = next((n for n, r in enumerate(rows[:top]) if r.startswith("Goal: ")), 0)
            rows.insert(goal + 1, f"{HEAD[what]}: {line}")
        return "\n".join(rows) + "\n"
    title = f"## {LISTS.get(what, what)}"
    if title not in rows:
        rows += ["", title]
    end = next((n for n, r in enumerate(rows) if n > rows.index(title) and r.startswith("## ")), len(rows))
    while rows[end - 1] == "" and end - 1 > rows.index(title):
        end -= 1
    rows.insert(end, line)
    return "\n".join(rows) + "\n"


def note(home: Path, name: str, what: str, text: str, now: datetime | None = None) -> str:
    """Add to a project's record. Returns what was done, in words."""
    now, what, at, said = now or datetime.now(), what.strip().lower(), slug(name), " ".join(text.split())
    if not at:
        raise Unfit("the project needs a name")
    if what not in (*HEAD, *LISTS, "closed"):
        raise Unfit(f"`what` is one of: {', '.join((*HEAD, *LISTS))}, closed")
    if not said:
        raise Unfit("there is nothing to write down")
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
        body = f"# {name.strip()}\n" if new else f.read_text(encoding="utf-8")
        if what in HEAD and (was := re.search(rf"^{HEAD[what]}: (.+)$", body.partition("\n## ")[0], re.M)) and was[1] != said:
            body = _put_in(body, "decided", f"- {now:%Y-%m-%d %H:%M}: The goal changed. It was: {was[1]}") if what == "goal" else _put_in(body, BEFORE, f"- until {now:%Y-%m-%d %H:%M}: {was[1]}")
        line = said if what in HEAD else f"- {now:%Y-%m-%d %H:%M}: {said}"
        store.put(f, _put_in(body, what, line) if what != "closed" else f"{body.rstrip()}\n\n## Closed\n\n{now:%Y-%m-%d}: {said}\n")
        if what == "closed":
            old.parent.mkdir(parents=True, exist_ok=True)
            if old.exists():                            # somebody has made the open one by hand, beside a closed one of that name
                old = old.with_name(f"{at}-{now:%Y%m%d-%H%M%S}.md")
            f.replace(old)
            return f"{at} is closed; its record is in {CLOSED.as_posix()}/{old.name}. If some of it will come back in other work, keep that as a skill or a memory."
    return f"Written down in {FOLDER.as_posix()}/{at}.md" + (", which begins with this." if new else ".")


def open_ones(home: Path) -> list[Path]:
    """The open ones, the one that was touched last first."""
    rows = []
    for p in (home / FOLDER).glob("*.md"):
        try:
            rows.append((p.stat().st_mtime, p))
        except OSError:
            continue
    return [p for _, p in sorted(rows, reverse=True)]


def _touched(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def read(path: Path) -> dict:
    """{name, goal, next, decided, failed, open, done}: the lists with one text for each entry, oldest first."""
    text = path.read_text(encoding="utf-8", errors="replace")
    out = {"name": next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), path.stem), **dict.fromkeys(HEAD, ""), **{k: [] for k in LISTS}}
    now_in, top = "", True
    for ln in text.splitlines():
        if ln.startswith("## "):
            top, now_in = False, next((k for k, v in LISTS.items() if v.lower() == ln[3:].strip().lower()), "")
        elif top and (m := re.match(r"(Goal|Next): (.+)", ln)):
            out[m[1].lower()] = m[2].strip()
        elif now_in and re.match(r"\s*[-*] ", ln):
            out[now_in].append(re.sub(r"^\s*[-*] ", "", ln).strip())
        elif now_in and ln.strip() and out[now_in]:
            out[now_in][-1] += " " + ln.strip()
    return out


def in_short(path: Path, most: int = WHOLE) -> str:
    """What a session needs to go on with it: the newest of each list. Where that is too much, the oldest entry of the longest list goes first."""
    got, cut = read(path), lambda t: t if len(t) <= LINE else t[:LINE] + " …"
    shown = {k: [cut(r) for r in got[k][-SHOWN[k]:]] for k in LISTS}
    out = [f"{HEAD[k]}: {cut(got[k])}" for k in HEAD if got[k]]
    while (size := sum(len(r) for rows in shown.values() for r in rows)) and size + sum(map(len, out)) > most:
        max(shown.values(), key=lambda rows: sum(map(len, rows))).pop(0)
    for k, title in LISTS.items():
        if got[k] and not shown[k]:
            out.append(f"{title}: {len(got[k])} in the file")
        if rows := shown[k]:
            out += [f"{title}{f' (the last {len(rows)} of {len(got[k])})' if len(got[k]) > len(rows) else ''}:", *(f"- {r}" for r in rows)]
    return "\n".join(out)


def orientation(home: Path, now: datetime) -> list[str]:
    """The open projects, for a session that opens or was compacted."""
    out, used, idle, here = [], 0, [], open_ones(home)
    awake = sum(now - datetime.fromtimestamp(t) <= ASLEEP for t in map(_touched, here))
    for p in here:
        try:
            ago = now - datetime.fromtimestamp(p.stat().st_mtime)
            text = in_short(p, min(WHOLE, max(MOST // max(awake, 1), LEAST)))
        except OSError:
            continue
        if ago > ASLEEP or used + len(text) > MOST:
            idle.append(f"{p.stem} ({ago.days} d)")
            continue
        used += len(text)
        out += [f"### {p.stem} ({FOLDER.as_posix()}/{p.name}, last written {'today' if ago.days < 1 else f'{ago.days} d ago'})", text]
    if not out and not idle:
        return []
    return ["## Your open projects", *out, *([f"Not shown, with the days since they were written in: {', '.join(idle)}."] if idle else []),
            "Add to a record as things happen, with project_note: above all what was decided, and what was tried and did not work."]
