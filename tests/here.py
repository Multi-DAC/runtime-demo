"""What the tests need to know about the system they run on. The cases were written on Windows; own() says them in this one's words."""
from __future__ import annotations

import functools
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest import SkipTest

WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
RUNTIME = Path(__file__).resolve().parent.parent
_ONLY_THERE = re.compile(r"robocopy|\bcmd /|\bwsl\b|/mnt/c|forfiles|taskkill|[D-Z]:[\\/]|\.exe")


def python() -> str:
    """The body's own; a clone of this tree has no venv and runs on the python that started the test."""
    p = RUNTIME / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
    return str(p) if p.exists() else sys.executable


def own(text: str) -> str:
    """C:\\Users\\user is /home/user where there is no C:."""
    if WINDOWS:
        return text
    text = re.sub(r"[A-Za-z]:[\\/][^\s'\"$;|,]*", lambda m: m[0].replace("\\", "/"), text)
    text = re.sub(r"(/mnt)?/c/Users/user|C:/Users/user", "/home/user", text)
    return re.sub(r"(?<![\w./])(/c/|C:/)", "/", text).replace("Temp/claude", f"Temp/claude-{os.getuid()}")


def cases(rows: list) -> list:
    """Those that mean something here: (tool, command) pairs, or commands."""
    return rows if WINDOWS else [r for r in rows if not _ONLY_THERE.search(r if isinstance(r, str) else r[1])]


def only(where: str):
    """@only("windows") or @only("posix"): for a test about something that the other systems don't have."""
    assert where in ("windows", "posix"), f"only({where!r}): another word would skip the test here and run it there"

    def wrap(f):
        @functools.wraps(f)
        def test(*a, **k):
            if (where == "windows") != WINDOWS:
                raise SkipTest(f"for {where}")
            return f(*a, **k)
        return test
    return wrap


def link(at: Path, to: Path) -> None:
    """A folder that is another one: a junction on Windows, which needs no rights, else a symbolic link."""
    if WINDOWS:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], capture_output=True, check=True)
    else:
        at.symlink_to(to, target_is_directory=True)


def program(folder: Path, name: str, says: str) -> Path:
    """A program that prints one line."""
    p = folder / (name + (".cmd" if WINDOWS else ""))
    p.write_text(f"@echo {says}\n" if WINDOWS else f"#!/bin/sh\necho '{says}'\n", encoding="utf-8")
    p.chmod(0o755)
    return p
