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

import os
import re
import shutil
import subprocess
import tempfile
import uuid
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
(allow file-read-metadata)
(allow file-read* file-write* (subpath (param "ROOM")))
(allow file-write-data (literal "/dev/null") (literal "/dev/tty"))
(deny network*)
"""


def _bwrap(folder: str, command: str, ahead: list[str]) -> list[str]:
    here = not ahead
    out = [*ahead, BWRAP, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--ro-bind", "/usr", "/usr"]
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


def line(kind: str, folder: Path, command: str, name: str = "") -> list[str]:
    """The command line that runs `command` in `folder` and keeps it there."""
    if kind == "bubblewrap":
        return _bwrap(str(folder), command, [])
    if kind == "wsl":
        return _bwrap(_in_wsl(folder), command, [which("wsl.exe") or "wsl.exe", "--exec"])
    if kind == "sandbox-exec":
        return ["/usr/bin/sandbox-exec", "-D", f"ROOM={os.path.realpath(folder)}", "-p", PROFILE, "/bin/sh", "-c", command]
    who = ["--user", f"{os.getuid()}:{os.getgid()}"] if not WINDOWS and kind == "docker" else []
    return [which(kind) or kind, "run", "--rm", "--pull", "never", "--name", name or f"room-{uuid.uuid4().hex[:12]}", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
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
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(line(kind, folder, command, name), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, cwd=str(folder),
                             env={k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA", "DOCKER_HOST", "XDG_RUNTIME_DIR")}, **QUIET)
        try:
            code, late = p.wait(timeout=timeout), ""
        except subprocess.TimeoutExpired:
            procs.end_tree(p.pid)
            if kind in ("docker", "podman"):              # what runs there is no child of ours
                subprocess.run([which(kind) or kind, "kill", name], capture_output=True, stdin=subprocess.DEVNULL, timeout=TRY_S, **QUIET)
            p.wait(timeout=TRY_S)
            code, late = 124, f"\n(ended after {timeout} s)"
        out.seek(0)
        text = out.read().decode("utf-8", "replace")
    if len(text) > SAYS:
        text = f"{text[:SAYS // 2]}\n… ({len(text) - SAYS} characters left out)\n{text[-SAYS // 2:]}"
    return code, text + late
