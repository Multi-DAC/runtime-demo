"""Apply an approved proposal to the body.

A proposal <id>.md whose status is `approved` and which has a sibling folder <id>/ holding
replacement files at runtime-relative paths (e.g. <id>/body/scheduler.py) is applied: the files are
copied over the runtime (originals backed up), the unit tests run, and on success the change is
committed as Agent with "approved by Operator" and the proposal moves to applied/. On failure the
originals are restored and the proposal is marked failed. The body restarts itself after a
successful change to code or config.

While a change is in but not yet tested, its originals lie in state/applying/<room>/, with undo.json saying what goes
where. If the body dies then, scripts/start.py puts them back before it starts the body again. Once the tests have passed the note is
called tested.json, and the next body finishes what is left: the commit, and the word to Operator.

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

from . import approvals, store
from .machine import alone, git
from .proposals import ID_SHAPE, _dir, _set_status, find, status_of
from .secrets import GateFailed, keyless, refuse_staged
from .sync import AUTHOR, _git, has_remote, push
from .workshop import moved_on

log = logging.getLogger("body.apply")
UNDO, TESTED, UNDONE = "undo.json", "tested.json", "undone.json"          # scripts/start.py knows the first and the last too
STILL_NEW = "NOT ALL originals could be put back ({} still new); tried again at the next pass and at the next start"
SUBJECT = "Agent proposal {}, approved by Operator"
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
            return f"is spelled {', '.join(n for n in os.listdir(at) if n.casefold() == p.casefold()) or 'in another way'} in the runtime"
        at = at / p
    if not (runtime / rel).resolve().is_relative_to(runtime.resolve()):
        return "leads out of the runtime"
    return None


def _uncommitted(runtime: Path, rels: list[Path]) -> list[str]:
    p = subprocess.run(git(runtime, "status", "--porcelain", "-z", "--", *[r.as_posix() for r in rels]),
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL, env=keyless())
    return [e[3:] for e in p.stdout.decode("utf-8", "replace").split("\0") if e] if p.returncode == 0 else []


def _put_back(runtime: Path, room: Path, had: dict[str, bool]) -> list[str]:
    """The originals, from the room's `backup`. Returns what could not be put back."""
    if (room / TESTED).exists():
        os.replace(room / TESTED, room / UNDO)             # half of it put back is nothing that was tested
    left = []
    for name, was_there in had.items():
        try:
            if was_there:
                shutil.copyfile(room / "backup" / name, runtime / name)
            else:
                (runtime / name).unlink(missing_ok=True)
        except OSError:
            left.append(name)
    if not left:
        (room / UNDO).unlink(missing_ok=True)              # else it stands, and is tried again
    return left


def _on_disk(path: Path) -> None:
    """Not only in the system's memory: a power cut leaves it there."""
    with path.open("r+b") as f:
        os.fsync(f.fileno())


def apply_one(runtime: Path, folder: Path, test_cmd: list[str] | None, python_bin: str, room: Path | None = None, pid: str = "",
              commit: Callable[[list[str]], str] | None = None) -> tuple[bool, str, list[str]]:
    """Copy files in, test, commit, keep or restore. Returns (ok, detail, relative paths changed). `room`: where the originals wait, so that a
    crash can't lose them. `commit` raises when it can't be done: a change that is not committed is not kept either."""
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
            return False, (f"refused: the runtime has changed {', '.join(moved)} since this was written, and applying it would "
                           "undo that. Agent can bring the workshop up to date and propose it again"), []
    edited = _uncommitted(runtime, rels)
    if edited:
        return False, (f"refused: {', '.join(edited)} in the live runtime has changes that were never committed, and applying "
                       "this would overwrite them"), []
    kept, noted = room or Path(tempfile.mkdtemp(prefix="agent-apply-")), False
    had = {r.as_posix(): (runtime / r).exists() for r in rels}
    try:
        for name in (n for n, was_there in had.items() if was_there):
            (kept / "backup" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(runtime / name, kept / "backup" / name)
            _on_disk(kept / "backup" / name)
        noted = True
        store.write_json(kept / UNDO, {"pid": pid, "had": had})             # from here on a crash is undone at the next start
        _on_disk(kept / UNDO)
        for f, rel in zip(files, rels):
            target = runtime / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)     # with a time of its own: git goes by size and second to see that a file changed
        cmd = test_cmd or [python_bin, str(runtime / "tests" / "run.py")]
        p = subprocess.run(cmd, capture_output=True, timeout=900, cwd=str(runtime), stdin=subprocess.DEVNULL, env=keyless())
        out = (p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace"))
        if p.returncode != 0:
            raise RuntimeError("tests failed:\n" + out[-800:])
        os.replace(kept / UNDO, kept / TESTED)
        note = commit(list(had)) if commit else ""         # what it is called now stays until that is written down too
        return True, f"{len(files)} file(s) applied, tests pass" + (f" . {note}" if note else ""), list(had)
    except Exception as e:  # noqa: BLE001
        left = _put_back(runtime, kept, had) if noted else []
        return False, ("restored originals" if not left else STILL_NEW.format(", ".join(left))) + f": {str(e)[-800:]}", []
    finally:
        if not room:
            shutil.rmtree(kept, ignore_errors=True)


def _commit(runtime: Path, pid: str, title: str, changed: list[str]) -> str:
    """Commit what this proposal changed and nothing else: what differs besides was not approved with it. Returns what there is to say of it."""
    if not (runtime / ".git").exists():
        return "the runtime is no git repository, so nothing is committed"

    def run(*args: str) -> str:
        code, out = _git(runtime, *args)
        if code:
            raise RuntimeError(f"it could not be committed (git {args[0] if args[0][0] != '-' else 'commit'}: {out[-300:] or f'code {code}'})")
        return out
    run("reset", "-q")                                     # something staged by hand stays as it is, but unstaged
    run("--literal-pathspecs", "add", "-f", "--", *changed)
    try:
        _, gate = refuse_staged(runtime)
    except GateFailed as e:
        raise RuntimeError(f"it could not be committed: {e}") from e
    if _git(runtime, "diff", "--cached", "--quiet")[0]:    # else it was committed before the body went down
        run(*AUTHOR, "commit", "-q", "-m", f"{SUBJECT.format(pid)}\n\n{title}")
    if not has_remote(runtime):
        return gate
    went, why = push(runtime)                              # a clone of the public repository can't be, and is not spoken of each time
    said = "" if went or "anyone can read" in why else f"committed here and not pushed ({why[:160]})"
    return " . ".join(filter(None, (gate, said)))


def _title(mdpath: Path) -> str:
    return (mdpath.read_text(encoding="utf-8", errors="replace").splitlines() or [""])[0].lstrip("# ").strip()


def _finish(cfg, pid: str, ok: bool, detail: str, changed: list[str], notify) -> tuple[str, bool, str, bool]:
    """Write down how it ended, and tell Operator. `changed`: the files that this body does not run with yet."""
    mdpath, needs_restart = _dir(cfg.home) / f"{pid}.md", any(c.split("/")[0] in CODE_DIRS for c in changed)
    if ok:
        log.info("proposal %s applied: %s (restart=%s)", pid, detail, needs_restart)
    else:
        log.error("proposal %s NOT applied: %s", pid, detail[:300])
    try:
        _set_status(mdpath, "applied" if ok else "failed", f"applied by the runtime: {detail[:600]}" if ok else detail[:300].replace("\n", " "))
        if ok:
            (_dir(cfg.home) / "applied").mkdir(exist_ok=True)
            mdpath.rename(_dir(cfg.home) / "applied" / mdpath.name)
    except OSError as e:
        log.error("the proposal %s could not be marked: %s", pid, e)
    if notify:
        try:
            notify(f"[runtime] proposal {pid} {'applied' if ok else 'could not be applied'}: {detail[:300]}"
                   + (" Restarting the runtime." if needs_restart else ""))
        except Exception:  # noqa: BLE001
            pass
    return pid, ok, detail, needs_restart


def _same(runtime: Path, room: Path, names) -> bool:
    try:
        return all((room / "files" / n).read_bytes() == (runtime / n).read_bytes() for n in names)
    except OSError:
        return False


def _left_by_a_crash(cfg, notify) -> list[tuple[str, bool, str, bool]]:
    """What an earlier body was in the middle of when it ended, and what could not be put back before."""
    out = []
    for room in sorted((cfg.state_dir / "applying").glob("*")):
        note = next((room / n for n in (TESTED, UNDONE, UNDO) if (room / n).is_file()), None)
        row = store.read_json(note, {}) if note else {}
        pid, had = row.get("pid", ""), row.get("had", {})
        if note and not pid:
            aside = cfg.state_dir / f"not-understood-{room.name}"
            os.replace(room, aside)
            said = f"a change was being tested when the runtime ended, and its note can't be read. Its files may still be in. The originals are in {aside / 'backup'}"
            log.error(said)
            if notify:
                notify(f"[runtime] {said}")
            continue
        if pid and note.name == TESTED:
            try:
                done = _git(cfg.runtime, "log", "-200", "--format=%s")[1].splitlines()
                if SUBJECT.format(pid) in done:              # it got that far; what a person has done to these files since is theirs
                    out.append(_finish(cfg, pid, True, "applied, tests pass; committed before the runtime ended", [], notify))
                    shutil.rmtree(room, ignore_errors=True)
                    continue
                if not _same(cfg.runtime, room, had):
                    raise RuntimeError("its files are not the ones that were tested any more")
                said = _commit(cfg.runtime, pid, _title(find(cfg.home, pid)) if find(cfg.home, pid) else "", list(had))
                out.append(_finish(cfg, pid, True, "applied, tests pass; finished after a restart" + (f" . {said}" if said else ""), [], notify))
            except RuntimeError as e:
                left = _put_back(cfg.runtime, room, had)
                out.append(_finish(cfg, pid, False, f"{'restored originals' if not left else STILL_NEW.format(', '.join(left))}: {e}", list(had), notify))
        elif pid:
            if left := _put_back(cfg.runtime, room, had) if note.name == UNDO else []:
                log.error("proposal %s: %s", pid, STILL_NEW.format(", ".join(left)))
                if not row.get("told") and notify:
                    notify(f"[runtime] proposal {pid}: {STILL_NEW.format(', '.join(left))}")
                store.write_json(note, {**row, "told": True})
            else:
                out.append(_finish(cfg, pid, False, "the originals are back. It was in and not through its tests when the runtime ended, or they could not be put back "
                                   "at once. Propose it again if it is still wanted", list(had) if note.name == UNDO else [], notify))
        if not (room / UNDO).exists():
            shutil.rmtree(room, ignore_errors=True)
    return out


def apply_approved(cfg, notify: Callable[[str], object] | None = None, test_cmd: list[str] | None = None,
                   tell: approvals.Send | None = None) -> list[tuple[str, bool, str, bool]]:
    """Apply every approved proposal that has files. Returns [(pid, ok, detail, needs_restart)]. `tell` sends a question to Operator and says
    under which number it arrived."""
    with alone(cfg.state_dir / "applying.lock") as mine:
        return _apply_approved(cfg, notify, test_cmd, tell) if mine else []         # else a supervisor is just putting something back


def _apply_approved(cfg, notify, test_cmd, tell) -> list[tuple[str, bool, str, bool]]:
    results = _left_by_a_crash(cfg, notify)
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
            ok, detail, changed = apply_one(cfg.runtime, held, test_cmd, cfg.python_bin, room, pid,
                                            lambda names, pid=pid, md=mdpath: _commit(cfg.runtime, pid, _title(md), names))
            results.append(_finish(cfg, pid, ok, detail, changed, notify))
            (room / TESTED).unlink(missing_ok=True)
        finally:
            if not (room / UNDO).exists() and not (room / TESTED).exists():         # either is for the next pass, or the next body
                shutil.rmtree(room, ignore_errors=True)
    return results
