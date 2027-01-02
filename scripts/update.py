"""Bring the runtime up to date.   python scripts/update.py

    python scripts/update.py            what is new, and whether it touches what keeps the agent in bounds
    python scripts/update.py --yes      takes it: merged and tested in a folder apart first, and only then here
    python scripts/update.py --back     the state before the last update

It takes the newest release (a tag like v1.4.0) once there is one, otherwise the newest commit; --to NAME takes another. Changes of your own and
proposals that you approved are commits here, so they are merged and stay. If a merge, a package or a test fails, nothing here has changed.
Operator runs it; the agent can't."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import venv
from datetime import datetime
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import approvals, paths, procs  # noqa: E402
from body.machine import QUIET, git, venv_python  # noqa: E402
from body.secrets import keyless  # noqa: E402

RELEASE = re.compile(r"v\d+\.\d+\.\d+")
AS = ("-c", "user.name=Operator", "-c", "user.email=operator@localhost")


class Trouble(Exception):
    pass


def call(args: list[str], what: str, within: int = 600, **kw) -> str:
    p = subprocess.run(args, capture_output=True, timeout=within, stdin=subprocess.DEVNULL, env=kw.pop("env", None) or keyless(), **QUIET, **kw)
    if p.returncode:
        raise Trouble(f"{what}: {(p.stderr or p.stdout).decode('utf-8', 'replace').strip()[-1500:]}")
    return p.stdout.decode("utf-8", "replace").strip()


def g(*args: str, at: Path = RUNTIME, what: str = "git") -> str:
    return call([*git(at), *args], what)


def target(to: str) -> tuple[str, str]:
    """(the commit, what to call it) that an update would bring."""
    remote = (g("remote").splitlines() or [""])[0]
    if not remote:
        raise Trouble("this copy has no remote to get anything from")
    g("fetch", "--tags", "--prune", remote, what="asking for what is new")
    if not to:
        new = sorted((t for t in g("tag", "--list", "v*").splitlines() if RELEASE.fullmatch(t)), key=lambda t: [int(x) for x in t[1:].split(".")])
        to = new[-1] if new else f"{remote}/{g('ls-remote', '--symref', remote, 'HEAD').split('refs/heads/')[1].split()[0]}"
    return g("rev-parse", "--verify", "--end-of-options", f"{to}^{{commit}}", what=f"there is no {to}"), to


class Half(Exception):
    """It went wrong, and not all of it is as it was."""


def wants(at: Path) -> dict[str, bytes]:
    """The lists of packages, and what is in each. Git may write its lines with another end in one place than in the other (core.autocrlf)."""
    return {f.name: f.read_bytes().replace(b"\r\n", b"\n") for f in sorted((at / "requirements").glob("*.txt"))}


def installed() -> list[str]:
    """Which of them this copy has installed: the base, and the optional ones that the setup put in."""
    have = {d.lower() for d in _packages(venv_python(RUNTIME))}
    marks = {"recall.txt": "sentence-transformers", "voice.txt": "edge-tts"}
    return ["base.txt", *(n for n, mark in marks.items() if mark in have)]


def _packages(py: Path) -> list[str]:
    if not py.is_file():
        return []
    said = call([str(py), "-I", "-c", "import importlib.metadata as m; print(*(d.name for d in m.distributions()))"], "asking for the packages")
    return said.split()


def put(py: Path, at: Path, lists: list[str]) -> None:
    for n in lists:
        call([str(py), "-I", "-m", "pip", "install", "--disable-pip-version-check", "-q", "--require-hashes", "-r", str(at / "requirements" / n)],
             f"installing {n}", within=3600)


def tried(commit: str, name: str) -> tuple[str, bool]:
    """Merge and test it in a worktree of its own. (the commit that came of it, whether the packages changed)."""
    room = paths.state() / "update"
    if room.exists():
        drop(room)
    g("worktree", "add", "--detach", str(room), "HEAD", what="making a folder to try it in")
    try:
        try:
            g(*AS, "merge", "--no-edit", "-m", f"Update to {name}", commit, at=room, what="merging")
        except Trouble as e:
            both = g("diff", "--name-only", "--diff-filter=U", at=room)
            raise Trouble(f"both sides changed the same lines in {', '.join(both.split())}; nothing here has changed. Merge {name} by hand"
                          if both else str(e)) from None
        new = wants(room) != wants(RUNTIME)
        py = venv_python(RUNTIME) if venv_python(RUNTIME).is_file() else Path(sys.executable)
        if new:
            print("Its packages are not the same: trying with new ones …", flush=True)
            venv.create(room / ".venv", with_pip=True)
            py = venv_python(room)
            put(py, room, ["base.txt"])
        print("Running its tests …", flush=True)
        said = call([str(py), str(room / "tests" / "run.py")], "its tests don't pass here", within=1800, cwd=str(room))
        print(said.splitlines()[-1] if said else "")
        return g("rev-parse", "HEAD", at=room), new
    finally:
        drop(room)


def drop(room: Path) -> None:
    subprocess.run([*git(RUNTIME), "worktree", "remove", "--force", str(room)], capture_output=True, stdin=subprocess.DEVNULL, env=keyless(), **QUIET)
    shutil.rmtree(room, ignore_errors=True)
    subprocess.run([*git(RUNTIME), "worktree", "prune"], capture_output=True, stdin=subprocess.DEVNULL, env=keyless(), **QUIET)


def move(commit: str, new_packages: bool) -> None:
    """This copy to that commit. --keep refuses where a file with changes of its own would be touched."""
    was, have, book = g("rev-parse", "HEAD"), installed(), paths.state() / "updated.json"
    before = book.read_bytes() if book.exists() else None
    g("reset", "--keep", commit, what="changing the files here")
    try:
        # before the packages: if this computer goes off in the middle of them, --back still knows the way
        book.write_text(json.dumps({"from": was, "to": commit, "packages": new_packages, "at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
        if new_packages:
            put(venv_python(RUNTIME), RUNTIME, have)
    except BaseException as e:             # also when it took too long, or Operator broke it off
        print("That went wrong; going back to what was here …", flush=True)
        g("reset", "--keep", was)
        book.unlink(missing_ok=True) if before is None else book.write_bytes(before)
        if new_packages:
            try:
                put(venv_python(RUNTIME), RUNTIME, have)
            except Exception as again:  # noqa: BLE001
                raise Half(f"{e or type(e).__name__}. The files here are as they were, but perhaps not all of the packages ({again}): "
                           f"python scripts/setup.py installs them again") from e
        raise


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--back", action="store_true")
    ap.add_argument("--to", default="", metavar="NAME")
    a = ap.parse_args()
    if os.environ.get("AGENT_BODY_BREATH"):
        print("This is Operator's to run.")
        return 2
    try:
        if (a.yes or a.back) and (pid := procs.lock_holder(paths.state())):
            raise Trouble(f"the runtime is running (process {pid}); stop it first")
        if a.yes or a.back:
            if edited := g("status", "--porcelain", "--untracked-files=no"):
                raise Trouble(f"there are changes here that are not committed, and an update could lose them:\n{edited}")
        if a.back:
            try:
                last = json.loads((paths.state() / "updated.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise Trouble("there was no update to go back from") from None
            if g("rev-parse", "HEAD") != last["to"]:
                raise Trouble(f"there are commits since that update; going back would lose them (git log {last['to'][:10]}..HEAD)")
            move(last["from"], last["packages"])
            print(f"Back at {last['from'][:10]}. Start the agent again.")
            return 0
        commit, name = target(a.to)
        news = g("log", "--no-merges", "--format=- %s", f"HEAD..{commit}").splitlines()
        if not news:
            print("Nothing new.")
            return 0
        files = g("diff", "--name-only", f"HEAD...{commit}").splitlines()
        watch = [f for f in files if approvals.watched(f)]
        print(f"{name}: {len(news)} commit(s), {len(files)} file(s).", *news[:40], *([f"… and {len(news) - 40} more"] if len(news) > 40 else []), sep="\n")
        if watch:
            print(f"Of the files, {len(watch)} keep the agent in bounds or run beside it: {', '.join(watch[:20])}{' …' if len(watch) > 20 else ''}")
        if not a.yes:
            print(f"All of it: git -C \"{RUNTIME}\" diff HEAD...{commit[:12]}\nTo take it: python scripts/update.py --yes")
            return 0
        made, new = tried(commit, name)
        move(made, new)
        print("Done. Start the agent again; if something is wrong, python scripts/update.py --back")
        return 0
    except Half as e:
        print(f"That did not work: {e}")
        return 1
    except (Trouble, subprocess.TimeoutExpired, OSError) as e:
        print(f"Nothing was changed: {e}")
        return 1
    except KeyboardInterrupt:
        print("Broken off. Nothing was changed.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
