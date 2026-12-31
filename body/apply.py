"""Apply an approved proposal to the body.

A proposal <id>.md whose status is `approved` and which has a sibling folder <id>/ holding
replacement files at runtime-relative paths (e.g. <id>/body/scheduler.py) is applied: the files are
copied over the runtime (originals backed up), the unit tests run, and on success the change is
committed as Agent with "approved by Operator" and the proposal moves to applied/. On failure the
originals are restored and the proposal is marked failed. The body restarts itself after a
successful change to code or config.

Operator's word is the authorisation; this only saves the copying. The status line is not that word, since the agent can
write it too: body/approvals.py holds what Operator's own message approved, down to the bytes, and nothing else goes in.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import approvals
from .machine import git
from .proposals import ID_SHAPE, _dir, _set_status, status_of
from .secrets import GateFailed, keyless, refuse_staged
from .sync import AUTHOR, may_not_push
from .workshop import moved_on

log = logging.getLogger("body.apply")
REPLACES = ".replaces.json"     # written by propose(from_workshop=True): the versions its files were written on top of
FORBIDDEN_TOP = {".env", "state", ".venv", ".git"}
CODE_DIRS = {"body", "memory_mcp", "hooks", "config", "scripts"}


def _pending(home: Path) -> list[tuple[str, Path, Path]]:
    d = _dir(home)
    out = []
    for p in sorted(d.glob("*.md")):
        if not ID_SHAPE.match(p.stem) or status_of(p) != "approved":
            continue
        folder = d / p.stem
        if folder.is_dir() and not (folder / ".attempted").exists():
            out.append((p.stem, p, folder))
    return out


def _files(folder: Path) -> list[Path]:
    return [f for f in folder.rglob("*") if f.is_file() and f.name not in (".attempted", REPLACES)]


def _out_of_bounds(runtime: Path, rel: Path) -> str | None:
    """Why a proposal may not write there. Many disks take .ENV for .env, and Windows takes `state.` or STATE~1 for state too."""
    if any(p in ("..", ".") or not p.isprintable() or re.search(r"[:\\]|~\d|[. ]$", p) for p in rel.parts):
        return "has a name that not every system reads the same way"
    if approvals.shadows(rel.as_posix()) and not (runtime / rel).exists():
        return "would be read in place of one of Python's own modules"
    if rel.parts[0].casefold() in FORBIDDEN_TOP:
        return "is outside what a proposal may change"
    at = runtime
    for p in rel.parts:
        if os.path.lexists(at / p) and p not in os.listdir(at):
            return f"is spelled {', '.join(n for n in os.listdir(at) if n.casefold() == p.casefold()) or 'in another way'} in the body"
        at = at / p
    if not (runtime / rel).resolve().is_relative_to(runtime.resolve()):
        return "leads out of the body"
    return None


def _uncommitted(runtime: Path, rels: list[Path]) -> list[str]:
    p = subprocess.run(git(runtime, "status", "--porcelain", "-z", "--", *[r.as_posix() for r in rels]),
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL, env=keyless())
    return [e[3:] for e in p.stdout.decode("utf-8", "replace").split("\0") if e] if p.returncode == 0 else []


def apply_one(runtime: Path, folder: Path, test_cmd: list[str] | None, python_bin: str) -> tuple[bool, str, list[str]]:
    """Copy files in, test, keep or restore. Returns (ok, detail, relative paths changed)."""
    files = _files(folder)
    if not files:
        return False, "the proposal folder holds no files", []
    rels = []
    for f in files:
        rel = f.relative_to(folder)
        if f.is_symlink() or not f.resolve().is_relative_to(folder.resolve()):
            return False, f"refused: {rel.as_posix()} is a link to somewhere else", []
        if why := _out_of_bounds(runtime, rel):
            return False, f"refused: {rel.as_posix()} {why}", []
        rels.append(rel)
    if (folder / REPLACES).exists():      # files are replaced whole, so an older proposal would undo a newer one
        moved = moved_on(runtime, json.loads((folder / REPLACES).read_text(encoding="utf-8")))
        if moved:
            return False, (f"refused: the body has changed {', '.join(moved)} since this was written, and applying it would "
                           "undo that. Agent can bring the workshop up to date and propose it again"), []
    edited = _uncommitted(runtime, rels)
    if edited:
        return False, (f"refused: {', '.join(edited)} in the live body has changes that were never committed, and applying "
                       "this would overwrite them"), []
    backup = Path(tempfile.mkdtemp(prefix="agent-apply-"))
    written: list[tuple[Path, Path | None]] = []   # (target, backup path or None if it was new)
    try:
        for f, rel in zip(files, rels):
            target = runtime / rel
            if target.exists():
                b = backup / rel
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, b)
                written.append((target, b))
            else:
                written.append((target, None))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)     # with a time of its own: git goes by size and second to see that a file changed
        cmd = test_cmd or [python_bin, str(runtime / "tests" / "run.py")]
        p = subprocess.run(cmd, capture_output=True, timeout=900, cwd=str(runtime), stdin=subprocess.DEVNULL, env=keyless())
        out = (p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace"))
        if p.returncode != 0:
            raise RuntimeError("tests failed:\n" + out[-800:])
        return True, f"{len(files)} file(s) applied, tests pass", [r.as_posix() for r in rels]
    except Exception as e:  # noqa: BLE001
        for target, b in written:
            try:
                if b is None:
                    target.unlink(missing_ok=True)
                else:
                    shutil.copy2(b, target)
            except OSError:
                pass
        return False, f"restored originals: {str(e)[-800:]}", []
    finally:
        shutil.rmtree(backup, ignore_errors=True)


def _commit(runtime: Path, pid: str, title: str, changed: list[str]) -> str:
    """Commit what this proposal changed and nothing else: what differs besides was not approved with it. Returns what the gate had to say."""
    def run(*args: str) -> None:
        subprocess.run(git(runtime, *args), capture_output=True, timeout=300, stdin=subprocess.DEVNULL, env=keyless())
    run("reset", "-q")                                     # something staged by hand stays as it is, but unstaged
    run("--literal-pathspecs", "add", "-f", "--", *changed)
    try:
        _, gate = refuse_staged(runtime)
        run(*AUTHOR, "commit", "-q", "-m", f"Agent proposal {pid}, approved by Operator\n\n{title}")
        if not may_not_push(runtime):                      # a clone of the public repository: this change is nobody else's
            run("push", "-q")
    except GateFailed as e:
        return f"NOT COMMITTED: {e}"
    return gate


def apply_approved(cfg, notify: Callable[[str], object] | None = None, test_cmd: list[str] | None = None,
                   tell: Callable[[str], int | None] | None = None) -> list[tuple[str, bool, str, bool]]:
    """Apply every approved proposal that has files. Returns [(pid, ok, detail, needs_restart)]. `tell` sends a question to Operator and says
    under which number it arrived."""
    results = []
    for pid, mdpath, folder in _pending(cfg.home):
        # a copy where the agent does not write: what is looked at is then what goes in
        (cfg.state_dir / "applying").mkdir(parents=True, exist_ok=True)
        room = Path(tempfile.mkdtemp(dir=cfg.state_dir / "applying"))
        held = room / "files"
        try:
            shutil.copytree(folder, held, symlinks=True)
            if not approvals.given(cfg.state_dir, pid, held):
                if tell and approvals.ask(cfg.state_dir, pid, held, tell):
                    log.warning("proposal %s is marked approved without a message of Operator's; asked", pid)
                continue
            approvals.withdraw(cfg.state_dir, pid)            # one yes, one attempt
            (folder / approvals.ATTEMPTED).write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
            ok, detail, changed = apply_one(cfg.runtime, held, test_cmd, cfg.python_bin)
        finally:
            shutil.rmtree(room, ignore_errors=True)
        needs_restart = False
        if ok:
            title = mdpath.read_text(encoding="utf-8", errors="replace").splitlines()[0].lstrip("# ").strip()
            if gate := _commit(cfg.runtime, pid, title, changed):
                detail = f"{detail} . {gate}"
            _set_status(mdpath, "applied", f"applied by the body: {detail}")
            applied_dir = _dir(cfg.home) / "applied"
            applied_dir.mkdir(exist_ok=True)
            mdpath.rename(applied_dir / mdpath.name)
            needs_restart = any(c.split("/")[0] in CODE_DIRS for c in changed)
            log.info("proposal %s applied: %s (restart=%s)", pid, detail, needs_restart)
        else:
            _set_status(mdpath, "failed", detail[:300].replace("\n", " "))
            log.error("proposal %s NOT applied: %s", pid, detail[:300])
        if notify:
            try:
                notify(f"[body] proposal {pid} {'applied' if ok else 'could not be applied'}: {detail[:300]}"
                       + (" Restarting the body." if needs_restart else ""))
            except Exception:  # noqa: BLE001
                pass
        results.append((pid, ok, detail, needs_restart))
    return results
