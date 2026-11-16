"""Apply an approved proposal to the body.

A proposal <id>.md whose status is `approved` and which has a sibling folder <id>/ holding
replacement files at runtime-relative paths (e.g. <id>/body/scheduler.py) is applied: the files are
copied over the runtime (originals backed up), the unit tests run, and on success the change is
committed as Agent with "approved by Operator" and the proposal moves to applied/. On failure the
originals are restored and the proposal is marked failed. The body restarts itself after a
successful change to code or config.

Operator's word is the authorisation; this only saves the copying.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

from .proposals import _dir, _set_status, status_of
from .secrets import refuse_staged

log = logging.getLogger("body.apply")
GIT = r"C:\Program Files\Git\cmd\git.exe"
FORBIDDEN_TOP = {".env", "state", ".venv", ".git"}
CODE_DIRS = {"body", "memory_mcp", "hooks", "config", "scripts"}


def _pending(home: Path) -> list[tuple[str, Path, Path]]:
    d = _dir(home)
    out = []
    for p in sorted(d.glob("*.md")):
        if p.name.lower() == "readme.md" or status_of(p) != "approved":
            continue
        folder = d / p.stem
        if folder.is_dir() and not (folder / ".attempted").exists():
            out.append((p.stem, p, folder))
    return out


def _files(folder: Path) -> list[Path]:
    return [f for f in folder.rglob("*") if f.is_file() and f.name != ".attempted"]


def apply_one(runtime: Path, folder: Path, test_cmd: list[str] | None, python_bin: str) -> tuple[bool, str, list[str]]:
    """Copy files in, test, keep or restore. Returns (ok, detail, relative paths changed)."""
    files = _files(folder)
    if not files:
        return False, "the proposal folder holds no files", []
    rels = []
    for f in files:
        rel = f.relative_to(folder)
        if rel.parts[0] in FORBIDDEN_TOP or ".." in rel.parts:
            return False, f"refused: {rel.as_posix()} is outside what a proposal may change", []
        rels.append(rel)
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
            shutil.copy2(f, target)
        cmd = test_cmd or [python_bin, str(runtime / "tests" / "test_body.py")]
        p = subprocess.run(cmd, capture_output=True, timeout=900, cwd=str(runtime))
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


def apply_approved(cfg, notify: Callable[[str], object] | None = None,
                   test_cmd: list[str] | None = None) -> list[tuple[str, bool, str, bool]]:
    """Apply every approved proposal that has files. Returns [(pid, ok, detail, needs_restart)]."""
    results = []
    for pid, mdpath, folder in _pending(cfg.home):
        (folder / ".attempted").write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        ok, detail, changed = apply_one(cfg.runtime, folder, test_cmd, cfg.python_bin)
        needs_restart = False
        if ok:
            title = mdpath.read_text(encoding="utf-8", errors="replace").splitlines()[0].lstrip("# ").strip()
            subprocess.run([GIT, "-C", str(cfg.runtime), "add", "-A"], capture_output=True, timeout=120)
            _, gate = refuse_staged(cfg.runtime)
            if gate:
                detail = f"{detail} . {gate}"
            subprocess.run([GIT, "-C", str(cfg.runtime), "-c", "user.name=Agent", "-c", "user.email=agent@example.com",
                            "commit", "-q", "-m", f"Agent proposal {pid}, approved by Operator\n\n{title}"],
                           capture_output=True, timeout=120)
            subprocess.run([GIT, "-C", str(cfg.runtime), "push", "-q"], capture_output=True, timeout=300)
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
