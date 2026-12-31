"""What differs from one operating system to the next: where git and a shell are, what a venv looks like, how a program is
found. Everything else in the body asks here, or uses os.path, which already follows the system's own rules."""
from __future__ import annotations

import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")
NAME = "windows" if WINDOWS else "macos" if MAC else "linux"
# a child that needs no console of its own must not open one: on Windows that is a window on somebody's screen
QUIET: dict = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


def exe(name: str) -> str:
    """A program's file name here."""
    return name + ".exe" if WINDOWS else name


def bare(name: str) -> str:
    """And back: how a process is called, whatever the system."""
    return name.lower().removesuffix(".exe")


def which(name: str) -> str:
    """The program's whole path, or "". shutil.which would look in the current folder first on Windows, and the body's
    current folder is one the agent writes in."""
    endings = [e for e in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(";") if e] if WINDOWS else [""]
    if WINDOWS and os.path.splitext(name)[1].upper() in (e.upper() for e in endings):
        endings = [""]
    folders = [""] if os.path.isabs(name) else [] if os.path.dirname(name) else os.environ.get("PATH", "").split(os.pathsep)
    for d in folders:
        d = d.strip('"')
        if d and not os.path.isabs(d) or not d and not os.path.isabs(name):
            continue
        for e in endings:
            p = os.path.join(d, name) + e.lower()
            if os.path.isfile(p) and (WINDOWS or os.access(p, os.X_OK)):
                return p
    return ""


def _windows_git() -> str:
    for base in ("ProgramW6432", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(base)
        p = root and os.path.join(root, *(("Programs",) if base == "LOCALAPPDATA" else ()), "Git", "cmd", "git.exe")
        if p and os.path.isfile(p):
            return p
    return ""


GIT = _windows_git() if WINDOWS else ""
GIT = GIT or which("git") or "git"


def git(repo, *args: str) -> list[str]:
    """A git command of the body's own. The agent works in these repositories, and a hook that lies in one would be run by
    the body, where no guard looks."""
    return [GIT, "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", "-C", str(repo), *args]


def _bash() -> str:
    """Bash, or "". On Windows only Git's: the bash.exe in System32 is another system's (WSL), with other paths."""
    if not WINDOWS:
        return which("bash") or ("/bin/bash" if os.path.isfile("/bin/bash") else "")
    p = Path(GIT).parent.parent / "bin" / "bash.exe"
    return str(p) if p.is_file() else ""


BASH = _bash()


def venv_python(folder: Path) -> Path:
    """The python of the virtual environment in `folder`."""
    return folder / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")


def temp() -> str:
    """The user's folder for what may be lost."""
    if WINDOWS:
        t = os.environ.get("TEMP") or os.environ.get("TMP") or ""
        # a Git Bash environment writes it /tmp
        return t if t and not t.startswith("/") else os.path.join(profile(), "AppData", "Local", "Temp")
    return (os.environ.get("TMPDIR") or "/tmp").rstrip("/") or "/tmp"


def profile() -> str:
    return (os.environ.get("USERPROFILE") if WINDOWS else "") or os.path.expanduser("~")


def search_path(first: list[str], path: str) -> str:
    """A PATH for the mind's programs. A service of the system starts with a short one, without the folders where people's
    own programs are."""
    home = Path.home()
    more = ([str(Path(GIT).parent), os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "GitHub CLI")] if WINDOWS else
            [str(home / ".local" / "bin"), *(["/opt/homebrew/bin"] if MAC else []), "/usr/local/bin"])
    have, out = path.split(os.pathsep) if path else [], []
    for d in [*first, *more, *have] if WINDOWS else [*first, *have, *more]:
        if d and d not in out:
            out.append(d)
    return os.pathsep.join(out)


@contextmanager
def alone(path: Path):
    """True while this process has the file locked, False when another has it. The system lets go of it when that one ends, however it ends.
    (The supervisor has the same in scripts/start.py, since it uses nothing from here.)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        try:
            if WINDOWS:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def only_mine(path: Path) -> None:
    """Nobody but this user may read the file or enter the folder. On Windows what lies in the profile is so already, and
    elsewhere the rights that are inherited are taken away."""
    if not WINDOWS:
        path.chmod(0o700 if path.is_dir() else 0o600)
        return
    if os.path.normcase(str(path.resolve())).startswith(os.path.normcase(profile()) + os.sep):
        return
    who = f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ.get('USERNAME', '')}"
    full = "(OI)(CI)F" if path.is_dir() else "F"
    subprocess.run([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe"), str(path), "/inheritance:r", "/grant:r",
                    f"{who}:{full}", f"*S-1-5-18:{full}"], capture_output=True, stdin=subprocess.DEVNULL, **QUIET)
