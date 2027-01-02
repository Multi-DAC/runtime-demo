"""Small JSON files that two processes share, or that must outlive a kill.

A file that can't be read is not an empty file. Take `wakeups.json` for empty when one read fails, and the
next write makes it so. And a file is replaced whole, so a kill in the middle of a write leaves the old one; what is new is
on the disk before it takes the old one's place, so a power cut does too."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading
import time
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path

from . import paths
from .machine import alone

log = logging.getLogger("body.store")
TRIES, PAUSE_S = 5, 0.05       # another process has it open for a moment
SET_ASIDE = "-unreadable-"     # in the name of a broken file
ASIDE: list[str] = []          # those that were moved aside, for the daily log


def read_json(path: Path, default):
    """What the file holds, or `default` when there is none. Raises OSError when it can't be read now. A file whose
    content is broken, or of another kind than `default`, is moved aside, by a name that says so, and counts as none."""
    for n in range(TRIES):
        try:
            found = json.loads(path.read_text(encoding="utf-8-sig"))          # Notepad puts a mark before the text
            if not isinstance(found, type(default)):
                raise ValueError(f"it holds a {type(found).__name__}, not a {type(default).__name__}")
            return found
        except FileNotFoundError:
            return default
        except (OSError, ValueError) as e:
            why = e
            if n < TRIES - 1:
                time.sleep(PAUSE_S)
    if isinstance(why, OSError):
        raise why
    aside = path.with_name(f"{path.stem}{SET_ASIDE}{datetime.now():%m%d-%H%M%S}{path.suffix}")
    os.replace(path, aside)
    ASIDE.append(aside.name)
    log.error("%s could not be understood (%s); it is kept as %s", path.name, why, aside.name)
    return default


def put(path: Path, text: str) -> None:
    """Replace the file in one step. Raises OSError when that can't be done now; the old file then stands."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", errors="backslashreplace") as f:          # half a character, as a mind now and then writes one, is no reason to keep nothing
            f.write(text)
            on_disk(f)
        for n in range(TRIES):
            try:
                os.replace(tmp, path)
                break
            except OSError:
                if n == TRIES - 1:
                    raise
                time.sleep(PAUSE_S)
    except BaseException:
        with suppress(OSError):
            tmp.unlink()
        raise
    if os.name != "nt":                # there the new name is on the disk only when the folder is; Windows keeps a book of its own
        with suppress(OSError):
            folder = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)


def on_disk(f) -> None:
    """Returns when what was written into this open file is on the disk, and not only in the system's memory."""
    f.flush()
    os.fsync(f.fileno())


def write_json(path: Path, data) -> None:
    put(path, json.dumps(data, ensure_ascii=False, indent=2))


_turns: dict[Path, threading.RLock] = {}


def _lock(path: Path) -> Path:
    """Beside the file, but for what lies in the home: that is the agent's, and is kept for good with all that is in it."""
    if not path.resolve().is_relative_to(paths.home().resolve()):
        return path.with_name(path.name + ".lock")
    (at := paths.state() / "locks").mkdir(parents=True, exist_ok=True)
    return at / f"{hashlib.sha256(os.path.normcase(path.resolve()).encode()).hexdigest()[:16]}.lock"


@contextmanager
def held(path: Path, wait_s: float = 10):
    """While one reads this file and writes it back, no other does, in this process or in another: what it added in between would be gone.
    Raises OSError when the others don't come to an end."""
    with _turns.setdefault(path, threading.RLock()):
        until = time.monotonic() + wait_s
        while True:
            with alone(_lock(path)) as mine:
                if mine:
                    yield
                    return
            if time.monotonic() > until:
                raise OSError(f"{path.name} is in use")
            time.sleep(0.02)


@contextmanager
def changing(path: Path, default):
    """What the file holds, to be changed in place; it is written back when it has been. Raises OSError, as the two above do."""
    with held(path):
        data = read_json(path, default)
        was = copy.deepcopy(data)
        yield data
        if data != was:
            write_json(path, data)


class Kept:
    """A file that only the body writes. `data` is what this body goes by; the file is for the next one. A read or a write
    that can't be done now is made up for at the next pass (`settle`), and nothing is written over what was not yet read.
    `join(found, have)`: what a late read makes of the two. `late`: there has been one, and nobody has acted on it yet."""

    def __init__(self, path: Path, empty, join=lambda found, have: found + have):
        self.path, self.data, self._join = path, empty, join
        self.unread, self.unwritten = True, False
        self._read()
        self.late = False

    def _read(self) -> None:
        try:
            found = read_json(self.path, type(self.data)())
        except OSError as e:
            log.error("%s can't be read (%s); tried again at the next pass", self.path.name, e)
            return
        self.unread, self.late, self.data = False, True, self._join(found, self.data)

    def save(self) -> None:
        self.unwritten = True
        if self.unread:
            self._read()
        if self.unread:
            return
        try:
            write_json(self.path, self.data)
            self.unwritten = False
        except OSError as e:
            log.error("%s was not written (%s); it is held in memory and written at the next pass", self.path.name, e)

    def settle(self) -> None:
        if self.unread:
            self._read()
        if self.unwritten:
            self.save()
