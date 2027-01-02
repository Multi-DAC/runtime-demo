"""Memories that are looked after.

Most of what an agent remembers of its surroundings stops being true in silence: a folder is moved, a setting changed, a file rewritten by
somebody else. A memory says nothing of that, and whoever reads it takes it for what is so. So a memory can have a check, written by the one
who knew what it rests on. The body makes it, without a mind: each day, and again at the moment at which the memory is shown (but for a script,
of which the day's look has to do).

    exists PATH                 there is such a file or folder
    gone PATH                   there is none
    has PATH :: TEXT            the file holds these words
    lacks PATH :: TEXT          it doesn't
    same PATH                   the file is as it was when the memory was written
    newer PATH :: 2d            something in it was written in the last two days (h and d)
    run tools/checks/x.py       a script of the agent's own: exit code 0 holds, 1 doesn't

A check that fails changes nothing in the memory. It may be the check that is out of date; to tell is the agent's, and until it has, the
memory is shown with what was seen. One that can't be made now (a disk that isn't plugged in) says just that."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from . import parts, paths, store
from .protect import elsewhere, names, private

FORMS = "exists PATH · gone PATH · has PATH :: TEXT · lacks PATH :: TEXT · same PATH · newer PATH :: 2d · run SCRIPT.py"
WITH_TEXT = ("has", "lacks", "newer")
KINDS = ("exists", "gone", "same", "run", *WITH_TEXT)
BOOK = "checks.json"                   # in the state: {memory: when its check last held, since when it fails, what was seen}
BIG, MANY = 20_000_000, 5000           # bytes of a file that is read, and files of a folder that are looked at
AT_ONCE_S, PATIENCE_S = 2.0, 300       # a check made while somebody waits for an answer may take so long; after one that took longer, the day's look has to do for a while
ROUND_S, FILE_S = 60, 5                # the whole morning round, since messages wait meanwhile, and the look at one file in it
SHOWN = 6                              # failed ones in one orientation
MOUNTS = {"Volumes": 1, "mnt": 1, "media": 2, "run/media": 2}          # where other disks appear, away from Windows, and how many folders down


_impatient_until = 0.0


class Unfit(ValueError):
    """What is wrong with a check, for the one who wrote it."""


def read(said: str) -> tuple[str, str, str]:
    """(kind, path, text) of a check as it was written."""
    kind, _, rest = said.strip().partition(" ")
    path, sep, text = (s.strip() for s in rest.partition("::"))
    kind, path = kind.lower(), path.strip("\"'`")
    if kind not in KINDS or not path or (kind in WITH_TEXT) != bool(text) or sep and not text:
        raise Unfit(f"{said.strip()[:120]!r} is no check. The forms: {FORMS}")
    if kind == "newer" and not re.fullmatch(r"\d+\s*[hd]", text, re.I):
        raise Unfit(f"{text!r} is no length of time; write 12h or 2d")
    return kind, path, text


def _at(path: str, home: Path) -> Path:
    from .shell import base_env, to_path
    at = to_path(path, str(home), base_env(str(home)))
    if not at:
        raise Unfit(f"the path {path!r} can't be read")
    if elsewhere(at):
        raise Unfit("it lies on another computer, and to ask there may take long or need a sign-in")
    if private(at) or {n for f in paths.with_keys() for n in names(str(f))} & names(at):
        raise Unfit("that file holds keys")
    return Path(at)


def _sum(at: Path) -> str:
    return hashlib.sha256(at.read_bytes()).hexdigest()


def written(said: str, home: Path) -> dict:
    """What is kept with the memory. Raises Unfit, also when the check doesn't hold at this moment: then either it is wrong or the memory."""
    kind = read(said)[0]
    if got := _in_time(lambda: _written(said, home), ROUND_S / 3 + 2 if kind == "run" else FILE_S):
        return got
    raise Unfit("it took too long, and the day's look would not get done with it")


def _written(said: str, home: Path) -> dict:
    kind, path, _ = read(said)
    row = {"check": f"{kind} {re.sub(r'[\r\n\t]+', ' ', said.strip().partition(' ')[2]).strip()}"}
    if kind == "same":
        at = _at(path, home)
        if not at.is_file() or at.stat().st_size > BIG:
            raise Unfit(f"there is no file {path}" if not at.is_file() else f"{path} is too large to be compared")
        row["sum"] = _sum(at)
    elif kind == "run":
        from .scheduler import check_file
        if wrong := check_file(path, home)[1]:
            raise Unfit(wrong)
    ok, saw = look(row, home, limit=ROUND_S / 3)
    if ok is not True:
        raise Unfit(f"it {'does not hold now' if ok is False else 'could not be made'}: {saw}")
    return row


def look(row: dict, home: Path, now: datetime | None = None, limit: float = 0) -> tuple[bool | None, str]:
    """(whether the check of this memory holds, what was seen). None: it can't be told now. `limit`: the seconds that a script may take."""
    try:
        return _look(row, home, now or datetime.now(), limit)
    except Unfit as e:
        return None, str(e)
    except OSError as e:
        return None, f"{type(e).__name__}: {e.strerror or e}"


def _disk(at: Path) -> Path | None:
    """The disk on which this would lie, if that isn't there now."""
    if at.anchor and not Path(at.anchor).exists():
        return Path(at.anchor)
    for top, down in MOUNTS.items() if os.name != "nt" else ():
        if not at.is_relative_to(root := Path("/") / top):
            continue
        rest = at.relative_to(root).parts
        for n in range(1, min(down, len(rest)) + 1):       # /media/usb as well as /media/ines/usb
            disk = root.joinpath(*rest[:n])
            if os.path.ismount(disk) or disk.is_file() or not disk.exists() and n == len(rest) and disk.suffix:          # the last: a file that lay beside the disks
                return None
            if not disk.exists() or not any(disk.iterdir()):                       # the folder may stay behind, empty
                return disk
    return None


def _look(row: dict, home: Path, now: datetime, limit: float) -> tuple[bool | None, str]:
    kind, path, text = read(str(row.get("check") or ""))
    if kind == "run":
        return _run(path, home, limit)
    at = _at(path, home)
    if away := _disk(at):
        return None, f"{away} is not there now"
    there = at.exists()
    if os.environ.get("AGENT_REHEARSAL") and at.is_relative_to(home) and (not there or kind == "newer"):
        return None, "this is a rehearsal in a copy of the home, in which not everything is, and nothing has its day"
    if kind in ("exists", "gone"):
        return there == (kind == "exists"), f"{path} {'exists' if there else 'does not exist'}"
    if not there:
        return False, f"{path} does not exist"
    if kind == "newer":
        return _newer(at, path, text, now)
    if not at.is_file():
        return None, f"{path} is a folder"
    if at.stat().st_size > BIG:
        return None, f"{path} is too large to be read"
    if kind == "same":
        when = f"{datetime.fromtimestamp(at.stat().st_mtime):%Y-%m-%d %H:%M}"
        return (True, f"{path} is as it was") if _sum(at) == row.get("sum") else (False, f"{path} has been changed since, last on {when}")
    plain = lambda s: " ".join(s.split()).casefold()                                        # noqa: E731
    if (words := _words(at.read_bytes())) is None:
        return None, f"{path} is no text"
    found = plain(text) in plain(words)
    return found == (kind == "has"), f"{path} {'holds' if found else 'does not hold'} {text[:80]!r}"


def _words(raw: bytes) -> str | None:
    """None when it is no text. Windows PowerShell writes UTF-16 with `>`, and read as anything else that holds no word at all."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    return None if b"\0" in raw[:8000] else raw.decode("utf-8-sig", "replace")


def _newer(at: Path, path: str, text: str, now: datetime) -> tuple[bool | None, str]:
    last = at.stat().st_mtime if at.is_file() else 0.0
    if at.is_dir():
        for n, f in enumerate(at.rglob("*")):
            if n >= MANY:
                return None, f"{path} holds more than {MANY} files"
            if f.is_file():
                last = max(last, f.stat().st_mtime)
    if not last:
        return False, f"{path} is empty"
    n, unit = int(re.match(r"\d+", text)[0]), text.strip()[-1].lower()
    when = datetime.fromtimestamp(last)
    return now - when <= timedelta(**{"hours" if unit == "h" else "days": n}), f"the newest in {path} is of {when:%Y-%m-%d %H:%M}"


def _run(path: str, home: Path, limit: float) -> tuple[bool | None, str]:
    import subprocess

    from .config import load
    from .housekeeping import CHECK_S, _ran
    from .machine import venv_python
    from .scheduler import check_file
    from .secrets import keyless
    at, wrong = check_file(path, home)
    if wrong:
        return None, wrong
    if os.environ.get("AGENT_REHEARSAL"):                  # no guard sees what the script does
        return None, "this is a rehearsal, in which no script is run"
    own = venv_python(home)
    try:
        code, said, error = _ran([str(own if own.is_file() else load().python_bin), str(at)], home, {**keyless(), "AGENT_HOME": str(home)}, min(limit or CHECK_S, CHECK_S))
    except subprocess.SubprocessError as e:
        return None, f"{path} did not come to an end: {str(e)[:120]}"
    said = " ".join(said.split())[:200]
    return {0: True, 1: False}.get(code), f"{path} ended with {code}" + (f": {said or ' '.join(error.split())[-200:]}" if said or error.strip() else "")


# ------------------------------------------------------------------ while somebody waits, and each day
def _book(state: Path) -> dict:
    try:
        return store.read_json(state / BOOK, {})
    except OSError:
        return {}


def _in_time(what: Callable, seconds: float):
    """what(), or None if it has no end by then: a disk that sleeps, or a drive whose server is off, can hold a thread for minutes."""
    got, wrong = [], []

    def go() -> None:
        try:
            got.append(what())
        except Unfit as e:
            wrong.append(e)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(seconds)
    if wrong:
        raise wrong[0]
    return got[0] if got else None


def _within(seconds: float, row: dict, home: Path, now: datetime | None = None) -> tuple[bool | None, str] | None:
    return _in_time(lambda: look(row, home, now, seconds), seconds + (2 if _is_script(row) else 0))           # a script is ended by its own limit, which takes a moment


def _is_script(row: dict) -> bool:
    return str(row.get("check")).strip().lower().startswith("run ")


def at_once(row: dict, home: Path) -> tuple[bool | None, str, str]:
    """The same as look(), for a memory that is about to be shown, and when that was seen: "" for just now. A script isn't started for it: what the
    day's look found has to do."""
    global _impatient_until
    if not _is_script(row) and time.monotonic() >= _impatient_until:
        if got := _within(AT_ONCE_S, row, home):
            return *got, ""
        _impatient_until = time.monotonic() + PATIENCE_S      # the next one would wait as long
    last = _book(paths.state()).get(str(row.get("id"))) or {}
    return (None if not last or last.get("unsure") else not last.get("fails")), last.get("saw") or ("it has not been made yet" if _is_script(row) else "it took too long"), str(last.get("looked") or last.get("held") or "")


def first(state: Path, ref: str, now: datetime) -> None:
    """A memory has just been written, and its check held."""
    stamp = now.isoformat(timespec="minutes")
    with store.changing(state / BOOK, {}) as book:
        book[ref] = {"held": stamp, "looked": stamp, "saw": "it held when this was written"}


def in_words(row: dict, home: Path | None = None) -> str:
    """For the line that shows the memory; "" when it has no check."""
    if not row.get("check") or row.get("faded") or not parts.on("self_check"):
        return ""
    ok, saw, when = at_once(row, home or paths.home())
    if ok:                                                 # with what was looked at: a check that asks too little holds too
        return f"its check {f'held on {when[:16].replace("T", " ")}' if when else 'holds now'}: {row['check']}"
    if ok is None:
        return f"its check can't be made now ({saw})"
    held = str((_book(paths.state()).get(str(row.get("id"))) or {}).get("held") or "")[:10]
    return f"NO LONGER HOLDS: {saw}{f' (it held on {held})' if held else ''}. Find out what is so now before you rely on it"


def _watched(home: Path) -> list[dict]:
    """The memories with a check that are still in use."""
    rows = {}
    for p in (home / "memory" / "items").glob("*.json"):
        try:
            row = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict):
            rows[str(row.get("id") or p.stem)] = row
    old = {str(o) for r in rows.values() for o in r.get("supersedes") or []}
    return [{**r, "id": ref} for ref, r in sorted(rows.items()) if r.get("check") and ref not in old and not r.get("faded")]


def every(home: Path, state: Path, now: datetime) -> tuple[int, list[tuple[dict, str]], list[dict], int]:
    """Make all checks. (how many there are, those that fail since now, each with what was seen, those that hold again, those for which there was no
    time). Those come first the next day."""
    book, out, broke, back, late, stamp, began = _book(state), {}, [], [], 0, now.isoformat(timespec="minutes"), time.monotonic()
    rows = sorted(_watched(home), key=lambda r: str((book.get(r["id"]) or {}).get("looked") or ""))
    for r in rows:
        was, left = book.get(r["id"]) or {}, ROUND_S - (time.monotonic() - began)
        if left <= 0:
            out[r["id"]], late = was, late + 1
            continue
        ok, saw = _within(min(left, ROUND_S / 3 if _is_script(r) else FILE_S), r, home, now) or (None, "it took too long")
        if ok is None:
            out[r["id"]] = {**was, "looked": stamp, **({} if was.get("fails") else {"unsure": True, "saw": saw})}
        elif ok:
            out[r["id"]] = {"held": stamp, "looked": stamp, "saw": saw}
            back += [r] if was.get("fails") else []
        else:
            out[r["id"]] = {"held": was.get("held") or str(r.get("created") or "")[:16], "looked": stamp, "fails": was.get("fails") or stamp, "saw": saw}
            broke += [] if was.get("fails") else [(r, saw)]
    store.write_json(state / BOOK, {k: v for k, v in out.items() if v})
    return len(rows), broke, back, late


def failing(home: Path, state: Path) -> list[tuple[dict, str]]:
    """What the last look found wrong, and what was seen, for the page: nothing is looked at again for it."""
    book = _book(state)
    return [(r, row["saw"]) for r in _watched(home) if (row := book.get(r["id"]) or {}).get("fails")]


def _quoted(row: dict) -> str:
    """A memory's words in short, unless a stranger may have put them there: those don't come unasked."""
    return "from outside, so its words stand only in itself (open_memory)." if row.get("outside") else f"\"{' '.join(str(row.get('content')).split())[:240]}\""


def orientation(home: Path, state: Path) -> list[str]:
    """What the last look found wrong and is so still, for a new session."""
    book = _book(state)
    fails = [(r, saw) for r in _watched(home) if (book.get(r["id"]) or {}).get("fails") for ok, saw, _ in [at_once(r, home)] if ok is False]
    if not fails:
        return []
    return ["## Memories that no longer hold", *(f"- {r['id']} ({str(r.get('created'))[:10]}): {_quoted(r)} But {saw}." for r, saw in fails[:SHOWN]),
            *([f"- and {len(fails) - SHOWN} more"] if len(fails) > SHOWN else []),
            "Find out what is so now. Then write it anew with `remember`, superseding the old one and with a check again, or forget it. If only the check was wrong, do the same with a better one."]
