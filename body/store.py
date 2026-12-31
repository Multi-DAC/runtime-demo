"""Small JSON files that two processes share, or that must outlive a kill.

A file that can't be read is not an empty file. Take `wakeups.json` for empty when one read fails, and the
next write makes it so. And a file is replaced whole, so a kill in the middle of a write leaves the old one."""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("body.store")
TRIES, PAUSE_S = 5, 0.05       # another process has it open for a moment
ASIDE: list[str] = []          # broken files moved aside, for the daily log


def read_json(path: Path, default):
    """What the file holds, or `default` when there is none. Raises OSError when it can't be read now. A file whose
    content is broken, or of another kind than `default`, is moved aside, by a name that says so, and counts as none."""
    for n in range(TRIES):
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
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
    aside = path.with_name(f"{path.stem}-unreadable-{datetime.now():%m%d-%H%M%S}{path.suffix}")
    os.replace(path, aside)
    ASIDE.append(aside.name)
    log.error("%s could not be understood (%s); it is kept as %s", path.name, why, aside.name)
    return default


def write_json(path: Path, data) -> None:
    """Replace the file in one step. Raises OSError when that can't be done now; the old file then stands."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for n in range(TRIES):
        try:
            os.replace(tmp, path)
            return
        except OSError:
            if n == TRIES - 1:
                raise
            time.sleep(PAUSE_S)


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
