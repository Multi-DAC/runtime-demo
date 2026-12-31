"""Whose yes it was, and to what.

A proposal lies in the agent's home, where the agent writes, so its status line proves nothing: a page it has read could
have talked it into `status: approved`. What lets a change into the body is the record here, in the state folder, which
the guard keeps the agent out of. It is made only when a message of Operator's own approves a proposal, and it holds a
digest of the files as they are at that moment. Files that change afterwards are not the ones approved.

AGENT_MAY_PASS_ON_APPROVALS=1 takes the agent's word for it (settle_proposal), for an Operator who prefers that."""
from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

from . import paths, store

FILE = "approvals.json"
NOT_CARRIED = (".attempted", ".replaces.json")
SENSITIVE = ("hooks/", "body/protect.py", "body/removal.py", "body/shell.py", "body/approvals.py", "body/apply.py", "body/proposals.py",
             "body/telegram.py", "body/secrets.py", "body/engines/")


def carried(folder: Path) -> list[str]:
    """The files a proposal would put into the body, as runtime-relative paths."""
    if not folder.is_dir():
        return []
    return sorted(f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file() and f.name not in NOT_CARRIED)


def digest(folder: Path) -> str:
    """Of the names and contents of all it carries; "" when it carries nothing."""
    names, h = carried(folder), hashlib.sha256()
    for name in names:
        body = (folder / name).read_bytes()
        h.update(f"{name}\0{len(body)}\0".encode() + body)
    return h.hexdigest() if names else ""


def said_of(folder: Path) -> str:
    """The files in a few words, and whether they are ones that keep the agent in bounds."""
    names = carried(folder)
    if not names:
        return "it carries no files"
    watch = [n for n in names if n.startswith(SENSITIVE)]
    return (f"{len(names)} file(s): {', '.join(names[:8])}" + (f" and {len(names) - 8} more" if len(names) > 8 else "")
            + (f". NOTE: {', '.join(watch[:4])} is part of what keeps the agent in bounds" if watch else ""))


def _change(state_dir: Path, pid: str, **what) -> None:
    all_ = store.read_json(state_dir / FILE, {})
    all_[pid] = {**all_.get(pid, {}), **what}
    store.write_json(state_dir / FILE, all_)


def told(state_dir: Path, pid: str, folder: Path) -> None:
    """Operator has been sent this proposal, with these files."""
    _change(state_dir, pid, told=digest(folder))


def give(state_dir: Path, pid: str, folder: Path) -> str | None:
    """Operator has said yes. None when that is on record; otherwise why it isn't: what lies there now is not what they were told of."""
    now, was = digest(folder), store.read_json(state_dir / FILE, {}).get(pid, {}).get("told")
    if was and now != was:
        _change(state_dir, pid, told=now)
        return f"NOT approved, because its files have changed since it was sent to you. Now {said_of(folder)}. Say `ok {pid}` again if you want that"
    _change(state_dir, pid, approved=now, at=datetime.now().isoformat(timespec="seconds"))
    return None


def given(state_dir: Path, pid: str, folder: Path) -> bool:
    """Whether Operator approved exactly this."""
    if paths.get("AGENT_MAY_PASS_ON_APPROVALS", "0").strip().lower() in ("1", "true", "yes", "on"):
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
