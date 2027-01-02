"""Whether everything that should be on record is, and whether there is a second copy of it.

Nothing can promise that no record is ever lost. This looks each morning for what is missing, so that a loss is known of while there is
still something to be done about it. First it does what the night could not, on a computer that is off at night: the record of the days and
the locked copy. Then it looks at what came and went since the last time, and Operator is told of each thing once. It puts no words back by
itself: what is missing from the daily log may have been taken out on purpose."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from . import backup, daylog, lasting, outcomes, paths, projects, sync
from .state import State
from .store import read_json, write_json

STALE = timedelta(days=2)          # a copy that is older than this has missed a night
WAITED = timedelta(days=3)         # a session that no copy has after so many nights
SETTLED = timedelta(minutes=10)    # a message may be on its way into the log
ENOUGH = 200                       # characters by which a message is known again
FIRST_LOOK = timedelta(days=7)
KEPT = re.compile(r"memory/((items|outcomes|promises)/[^/]+\.json|\d{4}-\d\d-\d\d\.md|sessions/[^/]+\.md|projects/(closed/)?[^/]+\.md|standing\.md)")
GROWS = re.compile(r"(\d{4}-\d\d-\d\d|(closed|projects)/[^/]+)\.md")                   # files that are only added to
NOTICE = re.compile(r"\[(runtime|body|proposals?)\b")                                # the body's own, which are not in the daily log ("body" until 2027)
LATE = re.compile(r"^\(Written \d\d:\d\d; it could not be sent until now\.\)\s*")     # body/outbox.py puts it before a reply
CUT = "more chars not logged]"
AT_ONCE = timedelta(minutes=2)     # the pieces of one long message follow each other within this


# ------------------------------------------------------------------ the backup
def copies(home: Path, now: datetime) -> dict:
    """What there is of a second copy, for the page and for the morning. `trouble`: why there is none that would help, or ""."""
    paths.look_again()
    to, said, trouble = paths.ruled("AGENT_BACKUP_TO"), [], ""
    if to:
        folder = Path(os.path.expanduser(to))
        last = max((datetime.strptime(m[1], "%Y%m%d-%H%M%S") for f in _names(folder) if (m := backup.NAME.fullmatch(f))), default=None)
        if last is None:
            trouble = f"There is no backup in {folder} yet; the first is due tonight (python scripts/backup.py makes one now)"
        elif now - last > STALE:
            trouble = f"The last backup in {folder} is of {last:%Y-%m-%d %H:%M}, and there should be one each night (python scripts/backup.py says what is wrong)"
        else:
            said.append(f"encrypted, of {last:%Y-%m-%d %H:%M}, in {folder}" + (", on the same disk" if _same_disk(folder, home) else ""))
    if at := _pushed(home):
        said.append(f"the agent home as of {at:%Y-%m-%d %H:%M}, at the remote of its repository")
    if not to and not said:
        trouble = ("There is no backup: the agent exists only on this computer's disk. If that breaks, it is gone. The setup makes an encrypted backup each night, "
                   "in a folder you name (--set backup=FOLDER)")
    elif not to:
        said.append("the messages and the full sessions are in no backup")
    return {"there": "; ".join(said), "trouble": trouble}


def copy_is_late(now: datetime) -> bool:
    """Whether one is to be made, and last night's was not."""
    paths.look_again()
    to = paths.ruled("AGENT_BACKUP_TO")
    return bool(to) and not any(now - datetime.strptime(m[1], "%Y%m%d-%H%M%S") < timedelta(days=1)
                                for f in _names(Path(os.path.expanduser(to))) if (m := backup.NAME.fullmatch(f)))


def _names(folder: Path) -> list[str]:
    try:
        return os.listdir(folder)
    except OSError:
        return []


def _same_disk(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_dev == b.stat().st_dev
    except OSError:
        return False


def _pushed(home: Path) -> datetime | None:
    """The time of the newest commit that the remote is known to have."""
    if not (home / ".git").exists() or not sync.has_remote(home):
        return None
    code, out = sync._git(home, "log", "-1", "--format=%ct", "@{u}")
    return datetime.fromtimestamp(int(out)) if code == 0 and out.strip().isdigit() else None


# ------------------------------------------------------------------ the morning's look
def look(home: Path, state: Path, now: datetime) -> tuple[list[tuple[str, str]], dict]:
    """(what is missing, as (what tells it from others, the words for it); what is to be remembered once Operator has been told)."""
    was = read_json(state / "records.json", {})
    found, new = [], dict(was)
    for name, piece in (("the messages", _messages), ("the days", _days), ("the memory", _memory), ("the form of the records", _forms), ("the sessions' backup", _unsealed), ("the backup", _second)):
        try:
            found += piece(home, state, now, was, new)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as e:
            found.append((f"unread {name}", f"{name} could not be looked through: {str(e)[:150]}"))
    new["told"] = sorted({key for key, _ in found})               # what has come right is told again if it goes wrong once more
    return [(key, words) for key, words in found if key not in was.get("told", [])], new


def _messages(home: Path, state: Path, now: datetime, was: dict, new: dict) -> list[tuple[str, str]]:
    """Each message, of either side, against the daily log of its day. The body's own notices are not written there."""
    plain, logs, out, marks = lambda t: " ".join(t.split()), {}, [], {}

    def days(at: datetime, late: bool = False) -> list[date]:
        """Its own and the next, and shortly after midnight the one before: what was written down at 23:59 may have gone out at 00:01. One that could not be sent at
        first stands in the log of the day on which it was written."""
        back = {at.date() - timedelta(days=n) for n in range(1, FIRST_LOOK.days + 1)} if late else set()
        return sorted({(at - timedelta(minutes=30)).date(), at.date(), at.date() + timedelta(days=1), *back})

    def logged(at: datetime, text: str, late: bool) -> bool:
        for d in days(at, late):
            if d not in logs:
                try:
                    logs[d] = plain((home / "memory" / f"{d}.md").read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    logs[d] = ""
            if text in logs[d]:
                return True
        return False
    for table, when, who in (("inbox", "received", "of Operator's"), ("said", "at", "of the agent's")):
        with State(state) as db:
            rows = [dict(r) for r in db.conn.execute(f"SELECT * FROM {table} WHERE id > ? AND {when} > ? ORDER BY id",
                                                     (was.get(table, 0), "" if table in was else (now - FIRST_LOOK).isoformat()))]
        lost, before, so_far = [], datetime.min, 0                               # when the one before went out, and how much was said at one go up to now
        for r in rows:
            at = datetime.fromisoformat(r[when])
            if now - at < SETTLED:
                break
            marks[table] = r["id"]
            late = table == "said" and bool(LATE.match(r["text"] or ""))
            text = plain(daylog.as_kept(LATE.sub("", r["text"] or "")))[:ENOUGH]
            if table == "said" and (r["file"] or NOTICE.match(text)) or not text:
                continue
            so_far, before = (so_far if at - before <= AT_ONCE else 0) + len(r["text"]), at
            if logged(at, text, late):
                continue
            the_end = late or so_far - len(r["text"]) >= daylog.CAP * 0.9                   # of a long one, which the log leaves out and says so
            if table == "inbox" or not the_end or not any(CUT in logs[d] for d in days(at, late)):
                lost.append(at)
        marks.setdefault(table, was.get(table, 0))
        if lost:
            out.append((f"{table} {lost[0]:%m-%d %H:%M}", f"{len(lost)} message(s) {who} are not in the daily log, the first of {lost[0]:%Y-%m-%d %H:%M}. "
                                                         "They stand whole in state/body.db, and on the page"))
    new |= marks                            # not before both are through: what is found now and then lost with an error would never be looked for again
    return out


def _days(home: Path, state: Path, now: datetime, was: dict, new: dict) -> list[tuple[str, str]]:
    days = missed_days(home, now)
    new["days"] = [d.isoformat() for d in days]
    days = [d for d in days if d.isoformat() not in was.get("days", [])]
    return [(f"days {days[-1]}", f"the session record of {len(days)} day(s) is missing, the first of {days[0]}")] if days else []


def missed_days(home: Path, now: datetime) -> list[date]:
    """Yesterday's is finished tonight; these should have been."""
    from memory_mcp import sessions
    return [d for d in sessions.wanting(home, now) if d < now.date() - timedelta(days=1)]


def _memory(home: Path, state: Path, now: datetime, was: dict, new: dict) -> list[tuple[str, str]]:
    """What the home's repository had at the last look, or has had since, and the disk has no more. A memory is replaced or let fade, and a daily log only grows."""
    if not (home / ".git").exists():
        return []
    code, head = sync._git(home, "rev-parse", "HEAD")
    if code:
        return []
    with State(state) as db:
        erased = {f"memory/items/{ref}.json" for ref in json.loads(db.get("erased") or "[]")}              # on the page, by Operator
    since = was.get("commit") or head
    if sync._git(home, "cat-file", "-e", f"{since}^{{commit}}")[0]:             # words were erased, and the history with them written anew
        since = head
    found: dict[str, tuple[str, list[str], str]] = {}                           # {file: (what is wrong with it, the lines that it has no more, a commit that has it as it was)}

    def see(name: str, base: str, fewer: bool) -> None:
        wrong, lines, at = found.get(name) or ("", [], base)
        wrong = wrong or _wrong_with(home / name)
        lines = list(dict.fromkeys([*lines, *(_lines_lost(home, base, name) if fewer and not wrong else [])]))
        if name not in erased and (wrong or lines):
            found[name] = wrong, lines, at
    for base in dict.fromkeys((since, head)):                                   # against the newest too: what was written since the last look can have gone as well
        code, out = sync._git(home, "-c", "core.quotepath=false", "diff", "--numstat", "--no-renames", base, "--", "memory")
        if code:
            raise OSError(out[-150:])
        for added, gone, name in (ln.split("\t", 2) for ln in out.split("\n") if ln.count("\t") >= 2):
            if KEPT.fullmatch(name):
                see(name, base[:10], gone != "0")
    if since != head:                                                           # and what came and went in between
        code, out = sync._git(home, "-c", "core.quotepath=false", "log", "--format=:%H", "--numstat", "--no-renames", f"{since}..{head}", "--", "memory")
        if code:
            raise OSError(out[-150:])
        at = ""
        for ln in filter(None, out.split("\n")):
            if ln.startswith(":"):
                at = f"{ln[1:11]}^"
            elif len(row := ln.split("\t", 2)) == 3 and row[1] != "0" and KEPT.fullmatch(row[2]):
                see(row[2], at, True)
    new["commit"] = head                                                        # not before: what couldn't be looked through now is looked through tomorrow
    key = lambda *what: hashlib.sha1(" ".join(what).encode()).hexdigest()[:10]                              # each loss by itself: a second one in the same file is news, and the first is not
    told, new["lost"], fresh = set(was.get("lost", [])), [], {}
    for name, (wrong, lines, at) in found.items():
        keys = {key(name, x): x for x in ([wrong] if wrong else lines)}
        new["lost"] += keys
        if news := [x for k, x in keys.items() if k not in told]:
            fresh[name] = (wrong or f"{len(news)} line(s) gone, the first: {news[0][:60]}", at)
    if not fresh:
        return []
    name, (_, at) = next(iter(fresh.items()))
    first = ", ".join(f"{n} ({w})" for n, (w, _) in list(fresh.items())[:5]) + (f" and {len(fresh) - 5} more" if len(fresh) > 5 else "")
    return [(f"memory {key(*new['lost'])}", f"{len(fresh)} file(s) of its memory have lost something since the last look: {first}. As it was: git -C \"{home}\" show {at}:{name}")]


def _moved(f: Path) -> list[Path]:
    """Where the record of a project is now that was closed since, or taken up again."""
    other = {"projects": f.parent / projects.CLOSED.name, "closed": f.parent.parent}.get(f.parent.name)
    its = lambda p: projects.slug(re.sub(r"-\d{8}-\d{6}$", "", p.stem))                       # one that was made by hand may be called Kiln.md, and is kiln.md from then on
    return [p for p in other.glob("*.md") if its(p) == its(f)] if other else []


def _lines_lost(home: Path, base: str, name: str) -> list[str]:
    """What a file that is only added to had then and has no more. A line in which somebody has put a word right is not lost, nor is one that got a name or a mark."""
    f = home / name
    if not (GROWS.fullmatch(f.name) or GROWS.fullmatch(f"{f.parent.name}/{f.name}")):
        return []
    code, out = sync._git(home, "show", f"{base}:{name}")
    if code:
        raise OSError(out[-150:])
    if f.parent.name in ("projects", "closed"):                                                             # above the entries stand the goal and the next step, which change
        out = "".join(out.partition("\n## ")[1:])
    has = [ln for p in ([f] if f.exists() else _moved(f)) for ln in p.read_text(encoding="utf-8-sig", errors="replace").splitlines()]
    words, there, new = lambda ln: set(re.findall(r"\w+", ln.lower())), {ln.strip() for ln in has}, []
    gone = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.startswith("#") and ln.strip() not in there]
    if gone:
        old = {ln.strip() for ln in out.splitlines()}
        new = [words(ln) for ln in has if ln.strip() not in old]
    return [ln for ln in gone if (w := words(ln)) and not any(len(w & n) >= 0.6 * len(w) for n in new)]


def _wrong_with(f: Path) -> str:
    try:
        text = f.read_text(encoding="utf-8-sig", errors="replace")
    except FileNotFoundError:
        return "" if _moved(f) else "gone"
    if not text.strip():
        return "empty"
    if f.suffix == ".json":
        try:
            row = json.loads(text)
        except ValueError:
            return "can't be read"
        return "" if isinstance(row, dict) and str(row.get("content" if f.parent.name == "items" else "what") or "").strip() else "says nothing any more"
    return ""


def _forms(home: Path, state: Path, now: datetime, was: dict, new: dict) -> list[tuple[str, str]]:
    """Records that a later version of this runtime has written, which happens when a home moves to a computer with an older one. They are read as far as they are
    understood; that something in them isn't has to be said."""
    later = 0
    for folder in ("items", *(k.folder.name for k in outcomes.KINDS)):
        for p in (home / "memory" / folder).glob("*.json"):
            try:
                row = json.loads(p.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):                 # the look at the memory tells of it
                continue
            later += isinstance(row, dict) and isinstance(row.get("format"), int) and row["format"] > lasting.VERSION
    return [("later form", f"{later} of its records were written by a newer version of this runtime. They can be read, but what is new in them is ignored here; update the runtime")] if later else []


def _unsealed(home: Path, state: Path, now: datetime, was: dict, new: dict) -> list[tuple[str, str]]:
    """Sessions that have waited for their copy while none was made. A great many are sealed over several nights, and that is no loss."""
    if not paths.ruled("AGENT_BACKUP_TO") or not backup.sessions_too():
        return []
    folder, late = Path(os.path.expanduser(paths.ruled("AGENT_BACKUP_TO"))), now - WAITED
    if any(datetime.strptime(m[1], "%Y%m%d-%H%M%S") > late for f in _names(folder) if (m := backup.SESSIONS.fullmatch(f))):
        return []
    old = [f for f, (_, _, changed) in backup.unsealed(folder).items() if datetime.fromtimestamp(changed / 1e9) < late]
    return [("sessions' copies", f"{len(old)} full session record(s) are in no backup, and the program that made them deletes them after a while "
                                 "(python scripts/backup.py says what is wrong)")] if old else []


def _second(home: Path, state: Path, now: datetime, was: dict, new: dict) -> list[tuple[str, str]]:
    got = copies(home, now)["trouble"]
    return [("second copy", got)] if got else []


def remember(state: Path, new: dict) -> None:
    write_json(state / "records.json", new)
