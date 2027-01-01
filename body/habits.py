"""What was done, breath by breath, put so briefly that a mind can read a month of it at once.

Whether five mornings' work was one routine is for a mind to judge, and no list of rules here tries to. What a mind can't do is
read the month to find out: the session records of a single busy week come to three million characters, and what is done every
Monday shows only over several of them. So each breath becomes one line: when, what it was for, how many calls it took, how many
of them failed, which skills were opened, and what was run and written, each thing named once.

Everything is taken from the daily logs and the session records in the home, so it holds whichever engine wrote them."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

DAYS = 30
STEPS = 18                # of one breath; past that, how many more
WHAT = 90                 # characters of what a breath was for
LINE = 200                # of a tool call in the record
WHOLE = 320_000           # characters of a month: some 80,000 tokens, which every mind that can do this work holds
KEPT_DAYS = 14            # of the calls that the guard writes down
NEAR_MIN = 15             # a time that a clerk gives is taken for a breath that began this close to it

SHELL = re.compile(r"bash|shell|command|terminal", re.I)
WRITER = re.compile(r"write|edit|replac|patch|creat", re.I)
LOOKER = re.compile(r"^(read|view|grep|glob|ls|list|find|search_|toolsearch|todo|taskoutput|bashoutput)", re.I)
# what looks, waits or glues: it says nothing of which work this was
PLAIN = set("cd echo ls dir cat head tail less grep rg sed awk wc sort uniq sleep true false export set find pwd date printf for do done if then fi "
            "else elif while until test [ [[ mkdir cut tr xargs tee touch local return read exit break continue which type stat file timeout nohup "
            "get-content get-childitem select-object select-string where-object foreach-object write-output write-host get-date".split())
HELD = re.compile(r"<<-?\s*['\"]?\w+.*|@['\"]\s.*", re.S)                       # a text that the command holds: a program, a message
QUOTED = re.compile(r"(['\"])(?!(?:[A-Za-z]:)?[\\/~])[^'\"]*\s[^'\"]*(?:\1|$)")      # and a shorter one, if it is no path
ASKED = re.compile(r"^(?:You asked to be woken|What you asked to be woken for|Your wait ran out).*? Your note: ", re.S)
SKILL = re.compile(r"skills[\\/]+([a-z0-9][a-z0-9-]*)[\\/]", re.I)
NAMED = re.compile(r"\"(?:skill|skill_name|name)\": \"([\w:-]+)\"")


# ------------------------------------------------------------------ how a call is written down
def tool_line(name: str, args: dict) -> str:
    """One line for a tool call in the session record."""
    if not isinstance(args, dict):
        return name
    for key in ("command", "CommandLine", "file_path", "Path", "TargetFile", "notebook_path", "query", "url", "pattern", "prompt",
                "text", "reason", "repo"):
        if isinstance(args.get(key), str):
            return f"{name}: {args[key][:LINE]}".replace("\n", " ")
    try:
        return f"{name}: {json.dumps(args, ensure_ascii=False)[:LINE]}"
    except (TypeError, ValueError):
        return name


def note_call(state: Path, line: str, when: datetime | None = None) -> None:
    """Written by the guard, for a CLI whose own record of a session nobody here can read: it sees every call before it runs."""
    when = when or datetime.now()
    book = state / "calls" / f"{when.date().isoformat()}.jsonl"
    if not book.exists():
        book.parent.mkdir(exist_ok=True)
        for old in sorted(book.parent.glob("*.jsonl"))[:-KEPT_DAYS]:          # by then they are in the session records
            old.unlink(missing_ok=True)
    with book.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps([when.astimezone().isoformat(timespec="seconds"), line], ensure_ascii=False) + "\n")


def noted(state: Path, day: date) -> list[tuple[datetime, str, str]]:
    """Those of one day, in the form in which an engine's read_transcript gives them."""
    out = []
    try:
        lines = (state / "calls" / f"{day.isoformat()}.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            at, line = json.loads(ln)
            out.append((datetime.fromisoformat(at), "tool", str(line)))
        except (ValueError, TypeError):
            continue
    return out


# ------------------------------------------------------------------ a month of it
@dataclass
class Breath:
    at: datetime                     # of its first call
    what: str                        # the message, the drive or the wake-up that it was for, in its first words
    calls: int = 0
    failed: int = 0
    steps: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        more = len(self.steps) - STEPS
        return (f"{self.at:%Y-%m-%d %H:%M} [{self.what}] {self.calls} calls" + (f", {self.failed} failed" if self.failed else "")
                + (f", opened {', '.join(self.skills)}" if self.skills else "") + ": " + ", ".join(self.steps[:STEPS])
                + (f" … {more} more" if more > 0 else ""))


def _word(piece: str) -> str:
    return re.split(r"[\\/]", piece.strip("\"'()`"))[-1]


def _steps(line: str) -> list[str]:
    """What a call did, without the particulars: the programs it ran and the first thing each was given, or the file it wrote."""
    name, _, rest = line.partition(": ")
    short = name.split("__")[-1]
    if "__" not in name and SHELL.search(name):
        out, rest = [], QUOTED.sub("", HELD.sub("", rest))
        for piece in re.split(r"&&|\|\||[;|]", rest):
            words = [w for w in piece.split() if not re.match(r"^\w+=", w) and w != "&"]
            if not words or _word(words[0]).lower() in PLAIN:
                continue
            prog = re.sub(r"\.(exe|cmd)$", "", _word(words[0]), flags=re.I)
            given = next((_word(w) for w in words[1:] if not w.startswith("-") and len(_word(w)) > 1), "")
            if re.fullmatch(r"[A-Za-z][\w.+-]*", prog):
                out.append(f"{prog} {given}"[:40].strip())
        return out
    if "__" not in name and LOOKER.match(name):
        return []
    if "__" not in name and WRITER.search(name):
        return [("writes " + "/".join(re.split(r"[\\/]", rest.strip().strip("\"'"))[-2:]))[:60]]
    return [short[:40]]


def opened(line: str) -> str:
    """The skill that a call opens, or "". Some CLIs have a tool for it; on the others the mind reads its SKILL.md, or runs what lies beside it."""
    name, _, rest = line.partition(": ")
    if name.lower() in ("skill", "activate_skill", "use_skill", "load_skill"):
        m = NAMED.search(rest) or re.match(r"\W*([\w:-]+)", rest)
        return m[1].split(":")[-1] if m else ""
    if WRITER.search(name) and not SHELL.search(name):
        return ""
    m = SKILL.search(rest)
    return m[1].lower() if m else ""


def _entries(path: Path) -> list[tuple[str, str, str]]:
    from memory_mcp.index import _parse_entries
    try:
        return _parse_entries(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return []


def _day(home: Path, day: date) -> list[Breath]:
    """A breath begins where the log has a message of Operator's or the head of a drive."""
    began = []
    for t, who, text in _entries(home / "memory" / f"{day.isoformat()}.md"):
        if who == "Operator" or who.startswith("drive "):
            what = ASKED.sub("", " ".join(text.partition(":")[2].split()))[:WHAT]
            began.append((t, what if who == "Operator" else f"{who}: {what}"))
    out, n, now = [], -1, None
    for t, who, text in _entries(home / "memory" / "sessions" / f"{day.isoformat()}.md"):
        if who not in ("tool", "tool (failed)"):
            continue
        was = n
        while n + 1 < len(began) and began[n + 1][0] <= t:
            n += 1
        if now is None or n != was:
            now = Breath(datetime.fromisoformat(f"{day.isoformat()}T{t}"), began[n][1] if n >= 0 else "begun the day before")
            out.append(now)
        line = text.partition(": ")[2]
        if who == "tool (failed)":
            now.failed += 1
            continue
        now.calls += 1
        if skill := opened(line):
            now.skills += [skill] if skill not in now.skills else []
        else:
            now.steps += [s for s in _steps(line) if s not in now.steps]
    return out


def month(home: Path, until: date | None = None, days: int = DAYS) -> list[Breath]:
    """Every breath that did something, the oldest first. Two steps or fewer are an answer, and no work."""
    until = until or date.today()
    return [b for n in range(days - 1, -1, -1) for b in _day(home, until - timedelta(days=n)) if len(b.steps) > 2]


def in_words(rows: list[Breath], most: int = WHOLE) -> str:
    """The newest of them that fit. What is left out is said."""
    lines, size = [], 0
    for b in reversed(rows):
        line = str(b)
        if (size := size + len(line) + 1) > most:
            lines.append(f"({len(rows) - len(lines)} earlier ones are left out)")
            break
        lines.append(line)
    return "\n".join(reversed(lines))


def borne_out(rows: list[Breath], times: list[str]) -> list[Breath]:
    """The breaths that these times stand for, each once. A clerk that says "done on the 3rd, the 10th and the 17th" is held to it."""
    out = []
    for t in times:
        try:
            at = datetime.fromisoformat(t.strip().replace(" ", "T"))
        except ValueError:
            continue
        near = min(rows, key=lambda b: abs(b.at.replace(tzinfo=None) - at), default=None)
        if near and abs(near.at.replace(tzinfo=None) - at) <= timedelta(minutes=NEAR_MIN) and near not in out:
            out.append(near)
    return out


# ------------------------------------------------------------------ which skills are opened
def uses(home: Path, state: Path, days: int = 90, until: date | None = None) -> dict[str, dict[str, int]]:
    """{skill: {day: how often}} from the session records. What was counted in a file is kept until the file changes."""
    from . import store
    book, until = state / "skill-uses.json", until or date.today()
    try:
        was = store.read_json(book, {})
    except OSError:
        was = {}
    now, out = {}, {}
    for n in range(days):
        day = (until - timedelta(days=n)).isoformat()
        f = home / "memory" / "sessions" / f"{day}.md"
        try:
            st = f.stat()
        except OSError:
            continue
        mark = f"{st.st_size}-{st.st_mtime_ns}"
        if (was.get(day) or {}).get("of") != mark:
            found: dict[str, int] = {}
            for _, who, text in _entries(f):
                if who == "tool" and (skill := opened(text.partition(": ")[2])):
                    found[skill] = found.get(skill, 0) + 1
            now[day] = {"of": mark, "skills": found}
        else:
            now[day] = was[day]
        for skill, times in now[day]["skills"].items():
            out.setdefault(skill, {})[day] = times
    if now != was:
        try:
            store.write_json(book, now)
        except OSError:
            pass
    return out
