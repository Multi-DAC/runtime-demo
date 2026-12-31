"""The workshop: Agent's own clone of the runtime, where the body can be changed and tested without the live
one being touched.

    C:\\Users\\user\\agent-scratch\\runtime-workshop    a git clone; its origin is the live runtime folder

Agent edits there freely and tests with the body's python, from the workshop:
    C:\\Users\\user\\agent-runtime\\.venv\\Scripts\\python.exe tests\\test_body.py
Then propose(title, body, from_workshop=True) packages what was changed into the proposal: the files go
into proposals/runtime/<id>/ at their runtime paths (so `ok <id>` applies them as usual), a diff goes
beside it as <id>.diff, and the workshop's test result goes into the proposal. The live body still changes
only on Operator's ok. `git pull` brings the workshop up to date with the live body; pushing is disabled.

What counts as Agent's change is measured against the commit the workshop last shared with the live body
(the merge base), not against the live files: a file the live body changed since then, and Agent did not,
is left out instead of being reverted, and a file both changed is a conflict that stops the packaging.
"""
from __future__ import annotations

import difflib
import os
import shutil
import subprocess
from pathlib import Path

GIT = r"C:\Program Files\Git\cmd\git.exe"
WORKSHOP = Path(os.environ.get("AGENT_WORKSHOP", r"C:\Users\user\agent-scratch\runtime-workshop"))
SKIP_TOP = {".env", "state", ".venv", ".git"}
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
CRLF, LF = bytes([13, 10]), bytes([10])


class WorkshopError(Exception):
    pass


def _git(repo: Path, *args: str, timeout: int = 120) -> tuple[int, bytes]:
    # stdin closed: inside the MCP tool server an inherited stdin blocks git (see body/secrets.py)
    p = subprocess.run([GIT, "-C", str(repo), *args], capture_output=True, timeout=timeout,
                       stdin=subprocess.DEVNULL, env={**os.environ, **GIT_ENV})
    return p.returncode, p.stdout


def _names(repo: Path, *args: str) -> list[str]:
    code, out = _git(repo, *args)
    return [n for n in out.decode("utf-8", "replace").split("\0") if n] if code == 0 else []


def _at_base(ws: Path, base: str, rel: str) -> bytes | None:
    code, out = _git(ws, "show", f"{base}:{rel}")
    return out if code == 0 else None


def _read(p: Path) -> bytes | None:
    try:
        return p.read_bytes()
    except OSError:
        return None


def _lf(b: bytes | None) -> bytes | None:
    """Compared with line endings evened out: git may store LF where the working tree holds CRLF."""
    return None if b is None else b.replace(CRLF, LF)


def changes(ws: Path, runtime: Path, base: str) -> dict:
    """{"files": Agent's added or changed files, "deleted": files removed, "conflicts": changed on both
    sides since `base`, "behind": changed only in the live body} as runtime-relative posix paths."""
    mine, deleted, conflicts, behind = [], [], [], []
    candidates = set(_names(ws, "ls-files", "-co", "--exclude-standard", "-z")) | set(_names(runtime, "ls-files", "-z"))
    for rel in sorted(candidates):
        if rel.split("/")[0] in SKIP_TOP or "__pycache__" in rel:
            continue
        w, live = _lf(_read(ws / rel)), _lf(_read(runtime / rel))
        if w == live:
            continue
        b = _lf(_at_base(ws, base, rel))
        agent_changed, live_changed = w != b, live != b
        if agent_changed and live_changed:
            conflicts.append(rel)
        elif agent_changed:
            (deleted if w is None else mine).append(rel)
        elif live_changed:
            behind.append(rel)
    return {"files": mine, "deleted": deleted, "conflicts": conflicts, "behind": behind}


def _diff(runtime: Path, ws: Path, rels: list[str]) -> str:
    out = []
    for rel in rels:
        a, b = _read(runtime / rel), _read(ws / rel)
        try:
            al = (a or b"").decode("utf-8").splitlines(keepends=True)
            bl = (b or b"").decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            out.append(f"Binary file {rel} differs\n")
            continue
        out += difflib.unified_diff(al, bl, fromfile=f"runtime/{rel}" if a is not None else "/dev/null",
                                    tofile=f"workshop/{rel}" if b is not None else "/dev/null")
    return "".join(out)


def run_tests(ws: Path, python_bin: str) -> tuple[bool, str]:
    p = subprocess.run([python_bin, str(ws / "tests" / "test_body.py")], cwd=str(ws), capture_output=True,
                       timeout=900, stdin=subprocess.DEVNULL, env={**os.environ, "AGENT_RUNTIME": str(ws)})
    out = p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
    passed = sum(1 for l in out.splitlines() if l.startswith("PASS "))
    failed = [l[5:] for l in out.splitlines() if l.startswith("FAIL ")]
    if p.returncode != 0:
        return False, f"{passed} passed, {len(failed)} FAILED ({', '.join(failed[:6])})\n" + out[-1500:]
    return True, f"{passed} passed"


def _blobs(repo: Path, commit: str) -> dict[str, str]:
    """{path: blob id} of every file in one commit."""
    return {path: meta.split()[2] for meta, _, path in (n.partition("\t") for n in _names(repo, "ls-tree", "-r", "-z", commit))}


def replaces(ws: Path, base: str, rels: list[str]) -> dict[str, list[str]]:
    """For each file, the versions this change was written on top of: the shared commit's, and any the workshop has
    committed since (an earlier proposal, say). "" stands for no such file."""
    _, since = _git(ws, "rev-list", f"{base}..HEAD")
    trees = [_blobs(ws, c) for c in [base, *since.decode().split()]]
    return {rel: sorted({t.get(rel, "") for t in trees}) for rel in rels}


def moved_on(runtime: Path, known: dict[str, list[str]]) -> list[str]:
    """The files whose version in the live body is none of those the change was written on top of: copying the
    change's file over one would undo whatever was applied in between."""
    live = _blobs(runtime, "HEAD")
    return [rel for rel, versions in known.items() if live.get(rel, "") not in versions]


def package(runtime: Path, python_bin: str, folder: Path, diff_path: Path, ws: Path | None = None) -> dict:
    """Check, test and copy the workshop's changes into a proposal folder. Raises WorkshopError with the reason."""
    ws = ws or WORKSHOP
    if not (ws / ".git").exists():
        raise WorkshopError(f"no workshop at {ws}")
    _git(ws, "fetch", "-q", "origin")
    code, base = _git(ws, "merge-base", "HEAD", "origin/main")
    if code != 0:
        raise WorkshopError("the workshop shares no history with the live body; clone it again")
    ch = changes(ws, runtime, base.decode().strip())
    if ch["conflicts"]:
        raise WorkshopError("the live body changed these since the workshop last caught up, and so did you: "
                            + ", ".join(ch["conflicts"]) + ". Commit your work there, `git pull`, re-test, propose again")
    if not ch["files"] and not ch["deleted"]:
        raise WorkshopError("the workshop holds no change to the body")
    ok, tests = run_tests(ws, python_bin)
    if not ok:
        raise WorkshopError("the workshop's tests fail: " + tests)
    for rel in ch["files"]:
        dest = folder / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ws / rel, dest)
    diff_path.write_text(_diff(runtime, ws, ch["files"] + ch["deleted"]), encoding="utf-8")
    return {**ch, "tests": tests, "replaces": replaces(ws, base.decode().strip(), ch["files"])}
