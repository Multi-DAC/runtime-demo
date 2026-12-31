"""Whose yes it was, and to what.

A proposal lies in the agent's home, where the agent writes, so its status line proves nothing: a page it has read could
have talked it into `status: approved`. What lets a change into the body is the record here, in the state folder, which
the guard keeps the agent out of. It is made only when a message of Operator's own approves a proposal, and it holds a
digest of the files as they are at that moment. Files that change afterwards are not the ones approved. A yes counts only
for files that Operator has been told of, and it is used up by one attempt: it can't be brought out again for a second.

AGENT_MAY_PASS_ON_APPROVALS=1 takes the agent's word for it (settle_proposal), for an Operator who prefers that."""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime
from pathlib import Path

from . import paths, store

FILE = "approvals.json"
ATTEMPTED = ".attempted"
NOT_CARRIED = (ATTEMPTED, ".replaces.json")
SENSITIVE = ("hooks/", "config/", "scripts/", "requirements/", "body/engines/", "body/direct/", "memory_mcp/server.py", ".git", *(f"body/{n}.py" for n in (
    "protect", "removal", "shell", "approvals", "apply", "proposals", "telegram", "secrets", "paths", "config", "main", "sync", "machine",
    "store", "workshop", "housekeeping", "service", "procs")))


def carried(folder: Path) -> list[str]:
    """The files a proposal would put into the body, as runtime-relative paths."""
    if not folder.is_dir():
        return []
    return sorted(f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file() and f.name not in NOT_CARRIED)


def digest(folder: Path) -> str:
    """Of the names and contents of all that is in it, the note of what it replaces too; "" when it carries nothing."""
    names, h = carried(folder), hashlib.sha256()
    for name in names and sorted(f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file() and f.name != ATTEMPTED):
        body = (folder / name).read_bytes()
        h.update(f"{name}\0{len(body)}\0".encode() + body)
    return h.hexdigest() if names else ""


def _watched(name: str) -> bool:
    """Whether it is part of what keeps the agent in bounds, or would be read in place of such a part: a file named like one
    of Python's own modules is imported instead of it."""
    low = name.casefold()
    return low.startswith(SENSITIVE) or low.endswith((".py", ".pth")) and ("/" not in low or Path(low).stem in sys.stdlib_module_names)


def said_of(folder: Path) -> str:
    """The files in a few words, and whether they are ones that keep the agent in bounds."""
    names = carried(folder)
    if not names:
        return "it carries no files"
    watch = [n for n in names if _watched(n)]
    return (f"{len(names)} file(s): {', '.join(names[:8])}" + (f" and {len(names) - 8} more" if len(names) > 8 else "")
            + (f". NOTE: {', '.join(watch[:4])} is part of what keeps the agent in bounds" if watch else ""))


def _change(state_dir: Path, pid: str, **what) -> None:
    all_ = store.read_json(state_dir / FILE, {})
    all_[pid] = {**all_.get(pid, {}), **what}
    store.write_json(state_dir / FILE, all_)


def told(state_dir: Path, pid: str, folder: Path) -> None:
    """Operator has been sent this proposal, with these files."""
    _change(state_dir, pid, told=digest(folder))


def was_told(state_dir: Path, pid: str) -> bool:
    """Whether Operator has been sent this proposal at all."""
    return "told" in store.read_json(state_dir / FILE, {}).get(pid, {})


def give(state_dir: Path, pid: str, folder: Path) -> str | None:
    """Operator has said yes. None when that is on record; otherwise why it isn't: they were not told of what lies there now."""
    now, was = digest(folder), store.read_json(state_dir / FILE, {}).get(pid, {}).get("told")
    if now and now != was:
        _change(state_dir, pid, told=now)
        return (f"NOT approved yet, because {'its files have changed since it was sent to you' if was else 'you had not been told which files it carries'}. "
                f"Now {said_of(folder)}. Say `ok {pid}` again if you want that")
    _change(state_dir, pid, approved=now, at=datetime.now().isoformat(timespec="seconds"))
    return None


def withdraw(state_dir: Path, pid: str) -> None:
    """The yes no longer stands: Operator has said something else, or it has been used."""
    if store.read_json(state_dir / FILE, {}).get(pid, {}).get("approved"):
        _change(state_dir, pid, approved="")


def given(state_dir: Path, pid: str, folder: Path) -> bool:
    """Whether Operator approved exactly this."""
    if paths.ruled("AGENT_MAY_PASS_ON_APPROVALS", "0").strip().lower() in ("1", "true", "yes", "on"):
        return True
    now = digest(folder)
    return bool(now) and store.read_json(state_dir / FILE, {}).get(pid, {}).get("approved") == now


def ask(state_dir: Path, pid: str, folder: Path) -> str | None:
    """What to ask Operator about a proposal that is marked approved and was not approved by them, or None if they have been asked."""
    now = digest(folder)
    if store.read_json(state_dir / FILE, {}).get(pid, {}).get("asked") == now:
        return None
    _change(state_dir, pid, asked=now, told=now)
    return (f"[body] Proposal {pid} is marked as approved, but not by a message of yours. It would change the body: {said_of(folder)}. "
            f"Reply `ok {pid}` to have it applied, or `no {pid}`.")
