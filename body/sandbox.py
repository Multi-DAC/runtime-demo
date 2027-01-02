"""A place for commands that somebody else thought of: one folder, no network, and nothing to be seen of the rest of this computer.

The guard reads a command and refuses what it knows to be harmful. That is enough for the agent, which means no harm, and not for a session that works by
itself on files and pages of strangers. So its commands run only where the system itself keeps them in:

    bubblewrap      Linux (the package is called bubblewrap, the program bwrap)
    wsl             the same inside WSL, for Windows
    sandbox-exec    a Mac; it is there already
    docker, podman  anywhere, with the image that AGENT_SANDBOX_IMAGE names; it is not fetched by itself

Nothing of this is installed by the runtime. Where nothing is found there are no commands, and whoever asks is told so. AGENT_SANDBOX in .env names one of
them, or "none"; left empty, the first that works is taken."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable
from contextlib import suppress
from functools import cache
from pathlib import Path

from . import paths, procs
from .machine import LINUX, MAC, QUIET, WINDOWS, which

KINDS = ("bubblewrap", "wsl", "sandbox-exec", "docker", "podman")
IMAGE = "python:3.12-slim"
SAYS = 20_000                     # characters of a command's output that are passed on
TRY_S = 30
BWRAP = "bwrap"
# what programs need to run, and nothing of anybody's own
SYSTEM = ("/etc/ld.so.cache", "/etc/alternatives", "/etc/ssl/openssl.cnf", "/etc/localtime")
PROFILE = """(version 1)
(deny default)
(import "system.sb")
(allow process-fork process-exec)
(allow sysctl-read)
(allow file-read* (subpath "/usr") (subpath "/bin") (subpath "/sbin") (subpath "/opt/homebrew") (subpath "/Library/Developer") (subpath "/Library/Frameworks/Python.framework")
    (subpath "/Applications/Xcode.app") (subpath "/private/var/select") (subpath "/private/var/db/xcode_select_link") (literal "/"))
(deny file-read* (subpath "/opt/homebrew/var") (subpath "/opt/homebrew/etc") (subpath "/usr/local/var") (subpath "/usr/local/etc"))
(allow file-read* (regex #"^(/opt/homebrew|/usr/local)/etc/(openssl|ca-certificates)"))
(allow file-read-metadata (literal "/private") (literal "/private/var") (literal "/private/etc") (literal "/private/tmp") (literal "/var") (literal "/etc") (literal "/tmp")
    (literal "/opt") (literal "/Library") (literal "/Applications") (subpath "/System") (subpath "/Library/Frameworks"))
(allow file-read* file-write* (subpath (param "ROOM")) (subpath (param "TEMP")))
(allow file-write-data (literal "/dev/null") (literal "/dev/tty"))
(deny network*)
"""


def _program(name: str, folder: Path) -> str:
    """Where it is. One that lies where the command can write is none: it would be started outside of the sandbox."""
    at = which(name)
    if at and Path(at).resolve().is_relative_to(folder.parent.resolve()):
        raise OSError(f"{at} is no {name} to trust: what runs in the sandbox could have put it there")
    return at or name


def _bwrap(folder: str, command: str, ahead: list[str]) -> list[str]:
    here = len(ahead) == 1
    out = [*ahead, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--ro-bind", "/usr", "/usr"]
    for d in ("/bin", "/sbin", "/lib", "/lib64"):
        if here and not os.path.islink(d) and os.path.isdir(d):
            out += ["--ro-bind", d, d]
        else:
            out += ["--symlink", f"usr{d}", d]
    for f in SYSTEM:
        out += ["--ro-bind-try", f, f]
    return [*out, "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", folder, "/work", "--chdir", "/work", "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
            "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8", "/bin/sh", "-c", command]


def _in_wsl(folder: Path) -> str:
    """C:\\rooms\\x as WSL calls it."""
    text = str(folder)
    return f"/mnt/{text[0].lower()}{text[2:].replace(os.sep, '/')}" if re.match(r"[A-Za-z]:\\", text) else text


def _mark(folder: Path) -> str:
    return f"agent-room={hashlib.sha256(str(folder.resolve()).encode()).hexdigest()[:16]}"


def clear(kind: str, folder: Path) -> None:
    """End what still runs for this folder and is no child of whoever asked for it: a container, and on a Mac what a command has left running."""
    for note in folder.parent.glob("*.group") if kind == "sandbox-exec" else ():
        with suppress(OSError, ValueError):
            _end_group(int(note.stem), int(note.read_text(encoding="utf-8")))
    if kind not in ("docker", "podman"):
        return
    how = {"capture_output": True, "text": True, "stdin": subprocess.DEVNULL, "timeout": TRY_S, **QUIET}
    try:
        if ids := subprocess.run([which(kind) or kind, "ps", "-q", "--filter", f"label={_mark(folder)}"], **how).stdout.split():
            subprocess.run([which(kind) or kind, "kill", *ids], **how)
    except (OSError, subprocess.SubprocessError):
        pass


def _end_group(pid: int, born: int) -> None:
    """All that this process has started and that has not gone its own way, also when it has ended itself. Not if the number is somebody else's by now."""
    if procs.created(pid) in (None, born):
        with suppress(OSError):
            os.killpg(pid, signal.SIGKILL)


def _listen(out) -> tuple[threading.Thread, Callable[[], str]]:
    """Take in what a command prints, and keep only its beginning and its end: what comes out of the walls must not fill this computer."""
    head, tail, seen, half = bytearray(), bytearray(), [0], SAYS * 2

    def take() -> None:
        while part := out.read1(65536):
            seen[0] += len(part)
            fits = half - len(head)
            head.extend(part[:fits])
            tail.extend(part[fits:])
            del tail[:-half]

    def said() -> str:
        if (more := seen[0] - len(head) - len(tail)) <= 0:
            text = bytes(head + tail).decode("utf-8", "replace")
            return text if len(text) <= SAYS else f"{text[:SAYS // 2]}\n… ({len(text) - SAYS} characters left out)\n{text[-SAYS // 2:]}"
        first, last = (bytes(x).decode("utf-8", "replace") for x in (head, tail))
        return f"{first[:SAYS // 2]}\n… (more than {more:,} characters left out)\n{last[-SAYS // 2:]}"
    (t := threading.Thread(target=take, name="room-out", daemon=True)).start()
    return t, said


def _temp(folder: Path) -> Path:
    """On a Mac: for what programs write down beside their work. The others have a /tmp of their own inside."""
    return folder.parent / "temp"


def line(kind: str, folder: Path, command: str, name: str = "") -> list[str]:
    """The command line that runs `command` in `folder` and keeps it there."""
    if kind == "bubblewrap":
        return _bwrap(str(folder), command, [_program(BWRAP, folder)])
    if kind == "wsl":
        return _bwrap(_in_wsl(folder), command, [_program("wsl.exe", folder), "--exec", BWRAP])
    if kind == "sandbox-exec":
        at, temp = Path(os.path.realpath(folder)), os.path.realpath(_temp(folder))
        above = {f"ABOVE{n}": str(p) for n, p in enumerate(at.parents)}          # to find out where it is, a program asks for each of them. Of anything else it can't even tell whether it exists
        return ["/usr/bin/sandbox-exec", *(w for k, v in {"ROOM": str(at), "TEMP": temp, **above}.items() for w in ("-D", f"{k}={v}")),
                "-p", PROFILE + "".join(f'(allow file-read-metadata (literal (param "{k}")))\n' for k in above), "/bin/sh", "-c", command]
    who = ["--user", f"{os.getuid()}:{os.getgid()}"] if not WINDOWS and kind == "docker" else []
    return [_program(kind, folder), "run", "--rm", "--pull", "never", "--name", name or f"room-{uuid.uuid4().hex[:12]}", "--label", _mark(folder), "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp", "--memory", "4g", "--pids-limit", "512", *who, "-e", "HOME=/tmp", "-v", f"{folder}:/work", "-w", "/work",
            paths.ruled("AGENT_SANDBOX_IMAGE") or IMAGE, "/bin/sh", "-c", command]


def _works(kind: str) -> bool:
    """Whether it is here, lets a command run, and keeps it in: what lies beside the room must not be there for it."""
    if {"bubblewrap": not LINUX or not which(BWRAP), "wsl": not WINDOWS or not which("wsl.exe"), "sandbox-exec": not MAC}.get(kind, not which(kind)):
        return False
    top = Path(tempfile.mkdtemp(prefix="agent-sandbox-")).resolve()
    try:
        (top / "room").mkdir()
        (top / "secret").write_text("seen", encoding="utf-8")
        beside = _in_wsl(top) if kind == "wsl" else str(top)
        code, said = run(top / "room", f"echo in > made && cat made && cat '{beside}/secret' ../secret", TRY_S, kind)
        return said.split()[:1] == ["in"] and "seen" not in said and (top / "room" / "made").is_file()
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        shutil.rmtree(top, ignore_errors=True)


@cache
def found() -> str:
    """Which of them works here, or ""."""
    wished = paths.ruled("AGENT_SANDBOX").strip().lower()
    if wished == "none" or wished and wished not in KINDS:
        return ""
    return next((k for k in ([wished] if wished else KINDS) if _works(k)), "")


def run(folder: Path, command: str, timeout: int, kind: str = "") -> tuple[int, str]:
    """(exit code, what it printed). When its time is up it is ended, with all that it has started."""
    kind = kind or found()
    if not kind:
        raise OSError("there is nothing here that could keep a command in")
    name = f"room-{uuid.uuid4().hex[:12]}"
    grouped = kind == "sandbox-exec"                      # bubblewrap ends what is left of a command with it, and so does a container
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA", "DOCKER_HOST", "XDG_RUNTIME_DIR")}
    if grouped:                                           # the command gets this as it is; the others start it with their own
        _temp(folder).mkdir(exist_ok=True)
        at = os.path.realpath(_temp(folder))
        env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": at, "TMPDIR": at, "LANG": "en_US.UTF-8"}
    args = line(kind, folder, command, name)
    if not os.path.isabs(args[0]):                        # the system would look for it on its own, in the current folder too
        raise FileNotFoundError(f"{args[0]} is not here")
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(folder), start_new_session=grouped, env=env, **QUIET)
    listening, said = _listen(p.stdout)
    born, note = procs.created(p.pid) or 0, folder.parent / f"{p.pid}.group"
    if grouped:
        note.write_text(str(born), encoding="utf-8")      # for clear(), should this process be ended meanwhile
    try:
        code, late = p.wait(timeout=timeout), ""
    except subprocess.TimeoutExpired:
        procs.end_tree(p.pid)
        if kind in ("docker", "podman"):                  # what runs there is no child of ours
            subprocess.run([args[0], "kill", name], capture_output=True, stdin=subprocess.DEVNULL, timeout=TRY_S, **QUIET)
        p.wait(timeout=TRY_S)
        code, late = 124, f"\n(ended after {timeout} s)"
    finally:
        if grouped:
            _end_group(p.pid, born)
            note.unlink(missing_ok=True)
    listening.join(5)
    if not listening.is_alive():                          # else something holds on to it, and closing it would wait for that
        p.stdout.close()
    return code, said() + late
