"""Git sync: the self tree after every breath; everything else nightly. A script's job, never a breath's."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import paths, procs
from .engines import active
from .machine import GIT, bare, git, which
from .secrets import GateFailed, in_outgoing, keyless, refuse_staged, staged_paths

log = logging.getLogger("body.sync")
AUTHOR = ["-c", "user.name=Agent", "-c", "user.email=agent@example.com", "-c", "commit.gpgsign=false"]        # a signature would wait for its owner
# git may never wait on a human: no terminal prompt, no credential-manager window, no askpass program
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}
TIMED_OUT = 124
STALE_LOCK_S = 600     # an index.lock this old, with no git alive, was left by a git that died
MAX_FILE_BYTES = 90 * 1024 * 1024      # GitHub refuses a push that holds any file over 100 MB
OVERSIZED = "oversized: "              # how a size skip is marked in a sync summary; Body.note_sync reads it


WAITS = "PUSH WAITS"                    # a push not tried this time, after others failed; Body.note_sync reads it
PUSH_AGAIN_MIN = (0, 5, 15, 60, 240)   # minutes after the first, second, ... failure in a row; the last repeats
_OPEN: dict[str, tuple[float, bool]] = {}      # address -> (when it was asked, whether anyone can read it)
_failed_pushes: dict[Path, tuple[int, float, str]] = {}      # repository -> (in a row, when to try again, why)
_looked: dict[Path, str] = {}                  # repository -> the last commit that was looked through, with all before it
PASSED = "agent.passed"           # a repository's own setting: the id of the commit up to which a person has looked at what the gate found


def git_running() -> bool | None:
    """Whether any git process is alive on this machine; None if that cannot be told."""
    try:
        now = procs.snapshot()
    except Exception:  # noqa: BLE001
        return None
    return any(bare(name) == "git" for _, name in now.values()) if now else None


def clear_stale_lock(repo: Path, now: float | None = None, git_alive=None) -> str:
    """Remove `.git/index.lock` only when it is older than STALE_LOCK_S and no git process is alive. A stale lock
    otherwise fails every sync until someone notices. Returns what it did;
    '' when there was no lock or it is young."""
    lock = repo / ".git" / "index.lock"
    try:
        age = (time.time() if now is None else now) - lock.stat().st_mtime
    except FileNotFoundError:
        return ""
    if age < STALE_LOCK_S:
        return ""
    alive = (git_alive or git_running)()
    if alive is not False:
        return "index.lock %.0f min old left in place: %s" % (age / 60, "a git is running" if alive else
                                                              "cannot tell whether a git is running")
    try:
        lock.unlink()
    except OSError as e:
        return "stale index.lock %.0f min old NOT removed: %s" % (age / 60, e)
    log.warning("removed stale %s (%.0f min old, no git process alive)", lock, age / 60)
    return "removed a stale index.lock (%.0f min old)" % (age / 60)


def _git(repo: Path, *args: str, timeout: int = 300, input: bytes | None = None) -> tuple[int, str]:
    """Run git with no way to wait on a human: stdin closed (or fed `input`), terminal and GUI credential
    prompts off. On timeout the whole process tree is ended before the pipes are drained, so a stuck
    helper cannot hold the call open; the result then says so (code TIMED_OUT)."""
    p = subprocess.Popen(git(repo, *args), stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**keyless(), **GIT_ENV})
    try:
        out, err = p.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        procs.end_tree(p.pid)
        out, err = p.communicate()
        text = (out.decode("utf-8", "replace") + err.decode("utf-8", "replace")).strip()
        log.error("git %s timed out after %ss in %s; process tree ended", " ".join(args[:2]), timeout, repo)
        return TIMED_OUT, f"git {' '.join(args[:2])} timed out after {timeout}s; process tree ended. {text[-200:]}".strip()
    text = (out.decode("utf-8", "replace") + err.decode("utf-8", "replace")).strip()
    return p.returncode, text


def has_remote(repo: Path) -> bool:
    code, out = _git(repo, "remote")
    return code == 0 and bool(out.strip())


def _for_anyone(url: str) -> str:
    """The address under which a stranger would try this repository, or "" when it is a folder or the like."""
    url = url.strip()
    if m := re.fullmatch(r"(?:https?|git)://(?:[^@/]*@)?(.+)", url, re.I):
        return f"https://{m[1]}"
    m = re.fullmatch(r"(?:git\+)?ssh://(?:[^@/]*@)?([\w.-]+)(?::\d+)?/(.+)", url, re.I) or re.fullmatch(r"(?:[\w.-]+@)?([\w.-]{2,}):/?([^\\].*)", url)
    return f"https://{_real_host(m[1])}/{m[2]}" if m else ""


def _real_host(name: str) -> str:
    """The host that ssh would go to: a person's settings can give one a name of their own. This asks ssh, not the network."""
    if ssh := which("ssh"):
        try:
            p = subprocess.run([ssh, "-G", name], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, env=keyless())
            name = next((ln.split()[1] for ln in p.stdout.splitlines() if ln.startswith("hostname ")), name)
        except (OSError, subprocess.TimeoutExpired, IndexError):
            pass
    return re.sub(r"^(?:alt)?ssh\.", "", name)


def uncommitted(repo: Path) -> dict[str, str] | None:
    """{file: what it holds, as a short sum} for all that is not as it was committed, and for the .env, which git is told to pass over. None when
    git can't say."""
    try:
        p = subprocess.run(git(repo, "status", "--porcelain", "-z", "--no-renames", "-uall"), capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL, env={**keyless(), **GIT_ENV})
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode:
        return None
    found = {}
    for name in [*(e[3:] for e in p.stdout.decode("utf-8", "replace").split("\0") if e), *([".env"] if (repo / ".env").exists() else [])]:
        try:
            found[name] = hashlib.sha256((repo / name).read_bytes()).hexdigest()[:16]
        except OSError:
            found[name] = "gone"
    return found


def _goes_to(repo: Path) -> tuple[str, str, str, bool]:
    """(the remote that this branch is pushed to, the branch, its full name there, whether that is written down). The body names them all when it pushes,
    so that what was looked at is what git does. The remote is "" when there is none, or no telling which: a plain `git push` would refuse, too."""
    branch = _git(repo, "symbolic-ref", "-q", "HEAD")[1].removeprefix("refs/heads/")          # --short says heads/main when a tag is called main, too
    code, out = _git(repo, "for-each-ref", "--format=%(push:remotename)|%(upstream:remotename)|%(upstream:remoteref)", f"refs/heads/{branch}") if branch else (1, "")
    push, follows, ref = (out.split("|") + ["", "", ""])[:3] if code == 0 else ("", "", "")
    names = _git(repo, "remote")[1].split()
    remote = push or follows or ("origin" if "origin" in names else names[0] if len(names) == 1 else "")
    same = f"refs/heads/{branch}"
    how = _git(repo, "config", "--get", "push.default")[1] or "simple"
    if not branch or remote == "." or how == "nothing" or how in ("upstream", "tracking") and follows and remote != follows \
            or remote and _git(repo, "config", "--get-all", f"remote.{remote}.push")[1]:
        return "", branch, same, False                               # or its owner has rules of their own for it
    if ref and remote == follows and ref != same:                    # git checkout -b fix origin/main: `fix` follows main, and is not to become it
        return remote if how in ("upstream", "tracking", "current") else "", branch, same if how == "current" else ref, True
    return remote, branch, same, bool(follows)


def _addresses(repo: Path, remote: str = "") -> list[str]:
    """Where a push of this repository goes, or one to this remote, as a stranger would write it."""
    remote = remote or _goes_to(repo)[0]
    code, urls = _git(repo, "remote", "get-url", "--push", "--all", remote) if remote else (1, "")
    return list(filter(None, map(_for_anyone, urls.splitlines() if code == 0 else [remote])))


def open_to_all(repo: Path) -> str:
    """The address this repository is pushed to when anyone can read it, else "". It is asked for as a stranger would:
    without this user's sign-in or settings. The answer holds for a day, since a repository can be opened up later."""
    return next((at for at in _addresses(repo) if _open(repo, at)), "")


def may_not_push(repo: Path) -> str:
    """Why this repository isn't pushed now, or ""."""
    if _allowed_in_public():
        return ""
    if at := open_to_all(repo):
        return f"anyone can read {at}. Make it private, or set AGENT_PUSH_IN_PUBLIC=1"
    for at in _addresses(repo):
        if re.match(r"https://(github\.com|gitlab\.com|bitbucket\.org|codeberg\.org)/", at, re.I) and at not in _OPEN:
            return f"{at} did not say whether anyone can read it; asked again the next time"
    return ""


def push(repo: Path) -> tuple[bool, str]:
    """Push this branch, if that may be: (whether it went, git's words or why not). Every push of the body's goes through here."""
    remote, branch, ref, known = _goes_to(repo)
    if not remote:
        if known:
            return False, f"not tried: {branch} follows a branch of another name. Push it once by hand (git push -u <remote> {branch})"
        return False, "not tried: there is no telling where to. Check out a branch, and name its remote (git push -u <remote> <branch>), or push it by hand"
    if why := may_not_push(repo):
        return False, f"not tried, because {why}"
    try:
        tip = _git(repo, "rev-parse", "HEAD")[1]
        seen = [_looked[repo]] if repo in _looked else []
        if re.fullmatch(r"[0-9a-f]{7,64}", passed := _git(repo, "config", "--local", "--get", PASSED)[1]):         # not HEAD, which would let through all to come
            seen += [_git(repo, "rev-parse", "-q", "--verify", f"{passed}^{{commit}}")[1]]
        seen = [*filter(None, seen)]
        found = in_outgoing(repo, tip, [remote], seen)
        if found and (out := [r for r in _git(repo, "remote")[1].split() if r != remote and any(_open(repo, at) for at in _addresses(repo, r))]):
            found = in_outgoing(repo, tip, [remote, *out], seen)                 # a fork: what its parent shows to everyone is no secret
    except (GateFailed, OSError, subprocess.SubprocessError) as e:
        _looked.pop(repo, None)                  # git may have thrown that commit away; all is looked through again
        return False, f"not tried: {e}"
    if found:
        named = ", ".join(f"{p} ({k})" for p, k in dict.fromkeys(found[:3])) + (f" +{len(found) - 3} more" if len(found) > 3 else "")
        back = f"{remote}/{ref.removeprefix('refs/heads/')}"
        undo = f"Take it out, then `git reset --soft {back}`: the next sync commits the rest anew. " if _git(repo, "rev-parse", "-q", "--verify", f"refs/remotes/{back}")[0] == 0 else ""
        return False, (f"not tried, because commits that are not there yet hold a credential: {named}. {undo}Replace the key where it is used. If it is none, or is replaced, "
                       f"`git config {PASSED} {tip[:12]}` lets all up to now through")
    _looked[repo] = tip
    # the commit that was looked at, not the branch, which may have moved on; and nothing else along with it
    code, out = _git(repo, "push", "-q", "--no-follow-tags", "--recurse-submodules=no", remote, f"{tip}:{ref}", timeout=600)
    if code == 0 and not known:
        _git(repo, "config", f"branch.{branch}.remote", remote)
        _git(repo, "config", f"branch.{branch}.merge", ref)
    return code == 0, out[-200:]


def _open(repo: Path, at: str) -> bool:
    when, is_open = _OPEN.get(at, (0.0, False))
    if time.time() - when > 86400:
        _OPEN.pop(at, None)
        answered = False
        _, proxy = _git(repo, "config", "--get", "http.proxy")
        with tempfile.TemporaryDirectory(prefix="agent-ask-", ignore_cleanup_errors=True) as d:
            env = {**{k: v for k, v in keyless().items() if not k.startswith("GIT_")}, **GIT_ENV, "GIT_CONFIG_GLOBAL": os.devnull, "HOME": d, "USERPROFILE": d}
            try:
                p = subprocess.run([GIT, "-c", "credential.helper=", *(["-c", f"http.proxy={proxy}"] if proxy else []), "ls-remote", "-q", at, "HEAD"], cwd=d, env=env, stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=60)
                is_open = p.returncode == 0
                answered = is_open or not re.search(rb"(?i)resolve host|failed to connect|timed out|connection|network", p.stderr)
            except (OSError, subprocess.TimeoutExpired):
                is_open = False
        if answered:                                 # else it is asked again the next time
            _OPEN[at] = time.time(), is_open
    return is_open


def skip_oversized(repo: Path, limit: int | None = None) -> str:
    """Unstage every staged file larger than `limit` (MAX_FILE_BYTES when None), log each path, and return a
    summary, '' when there is none. Call between `git add -A` and the commit.

    A file over GitHub's size limit in a commit makes GitHub refuse that push, and every push
    after it, until the file is taken out of the unpushed commits by hand. The file stays on disk. Until it is
    moved or ignored it is staged and skipped again at every sync, with a warning each time, like a credential
    carrier: the repetition is the reminder. A tracked file that grows past the limit keeps its last committed
    content in the repository."""
    limit = MAX_FILE_BYTES if limit is None else limit
    skipped, stuck = [], []
    for path in staged_paths(repo):
        try:
            size = (repo / path).lstat().st_size      # the worktree copy `add -A` has just staged
        except OSError:
            continue
        if size <= limit:
            continue
        code, _ = _git(repo, "restore", "--staged", "--", path)
        if code != 0:                                 # unborn HEAD, or an older git
            code, _ = _git(repo, "rm", "--cached", "-q", "--", path)
        if code == 0:
            skipped.append(f"{path} ({size / 2 ** 20:.1f} MB)")
            log.warning("size skip: left %s out of the commit (%.1f MB, limit %.0f MB)", path, size / 2 ** 20,
                        limit / 2 ** 20)
        else:
            stuck.append(f"{path} ({size / 2 ** 20:.1f} MB)")
            log.error("size skip: COULD NOT unstage %s (%.1f MB); the push will be refused", path, size / 2 ** 20)
    bits = []
    if skipped:
        bits.append("skipped " + ", ".join(skipped[:3]) + (f" +{len(skipped) - 3} more" if len(skipped) > 3 else ""))
    if stuck:
        bits.append("COULD NOT skip " + ", ".join(stuck[:3]) + (f" +{len(stuck) - 3} more" if len(stuck) > 3 else ""))
    return OVERSIZED + "; ".join(bits) if bits else ""


BUSY_RE = re.compile(r"unable to index file '([^']+)'")
BUSY_TRIES, BUSY_WAIT_S = 3, 2.0


def add_all(repo: Path, tries: int = BUSY_TRIES, wait_s: float = BUSY_WAIT_S, sleep=time.sleep) -> tuple[int, str, list[str]]:
    """`git add -A`, tolerant of files another process is writing at that moment.

    While a background job writes into the self tree, `git add` fails with "unable to index file '<file>': failed to
    insert into database": git read a file whose size changed under it. Retry a few times (the writer usually finishes in a moment); if the same files still cannot
    be read, add everything else and leave those out of this commit (they are added at the next sync). Returns
    (code, output, busy paths left out)."""
    code, out = _git(repo, "add", "-A")
    busy: list[str] = []
    for attempt in range(tries):
        if code == 0:
            break
        found = BUSY_RE.findall(out)
        if not found:
            break                                     # some other failure: report it as before
        sleep(wait_s)
        if attempt == 0:                              # the writer has usually finished by now: try it all again
            code, out = _git(repo, "add", "-A")
            continue
        busy = sorted(set(busy) | set(found))
        code, out = _git(repo, "add", "-A", "--", ".", *[f":(exclude,literal){p}" for p in busy])
    if code == 0 and busy:
        log.warning("busy skip: left %s out of this commit (being written)", ", ".join(busy[:3]) +
                    (f" +{len(busy) - 3} more" if len(busy) > 3 else ""))
    return code, out, busy


def commit(repo: Path, message: str) -> str:
    """All that has changed, without what holds credentials or is too large. What went wrong, or ""."""
    code, out, _ = add_all(repo)
    if code:
        return f"git add: {out[-200:]}"
    try:
        refuse_staged(repo)
    except GateFailed as e:
        return str(e)
    skip_oversized(repo)
    if not _git(repo, "diff", "--cached", "--quiet")[0]:
        return ""
    code, out = _git(repo, *AUTHOR, "commit", "-q", "-m", message)
    return f"git commit: {out[-200:]}" if code else ""


def commit_and_push(repo: Path, message: str, progress=None, patient: bool = False) -> str:
    """Stage everything, commit if dirty, push if a remote exists. Returns a one-line summary.
    `progress(step)` is called before each git step (add, credentials, size, status, commit, remote, push).
    `patient`: after pushes that failed, the next ones wait longer and longer. A push that can't get through (a commit
    grown too large, a dead network) takes its whole timeout, and it would do so after every breath."""
    step = progress or (lambda s: None)
    if not (repo / ".git").exists():
        return "not a git repo"
    cleared = clear_stale_lock(repo)
    step("add")
    code, out, _busy = add_all(repo)
    if code != 0:                          # a stale index.lock once hid four days behind "nothing new"
        return f"ADD FAILED: {out[-200:]}" + (f" ({cleared})" if cleared else "")
    step("credentials")
    try:
        _, gate = refuse_staged(repo)      # between add and status: what it pulls must not be counted dirty
    except GateFailed as e:
        return f"commit failed: {e}"
    step("size")
    try:
        big = skip_oversized(repo)
    except (OSError, subprocess.SubprocessError) as e:
        log.error("size skip could not run in %s: %s", repo, e)
        big = ""
    step("status")
    # Dirty means something is staged. `status --porcelain` would also list a cloned repo inside the
    # tree whose own files changed; the parent can't stage that, so the commit would fail and skip the push.
    code, _ = _git(repo, "diff", "--cached", "--quiet")
    dirty = code != 0
    tail = "".join(f" . {x}" for x in (gate, cleared, big) if x)      # the size skip last: note_sync reads to the end
    if dirty:
        step("commit")
        args = [*AUTHOR, "commit", "-q", "-m", message]
        code, out = _git(repo, *args)
        if code != 0:
            return f"commit failed: {out[-200:]}" + tail
    step("remote")
    if not has_remote(repo):
        return ("committed, " if dirty else "clean, ") + "no remote" + tail
    fails, again, why = _failed_pushes.get(repo, (0, 0.0, ""))
    if patient and time.time() < again:
        return ("committed, " if dirty else "") + f"{WAITS} until {time.strftime('%H:%M', time.localtime(again))} (failed {fails} times: {why})" + tail
    step("push")
    went, out = push(repo)
    if not went:
        if not out.startswith("not tried"):
            _failed_pushes[repo] = (fails + 1, time.time() + 60 * PUSH_AGAIN_MIN[min(fails, len(PUSH_AGAIN_MIN) - 1)], out[-100:])
        return ("committed, " if dirty else "") + f"PUSH FAILED: {out}" + tail
    _failed_pushes.pop(repo, None)
    return ("committed and pushed" if dirty else "pushed (nothing new)") + tail


def _allowed_in_public() -> bool:
    return paths.ruled("AGENT_PUSH_IN_PUBLIC", "0").strip().lower() in ("1", "true", "yes", "on")


def push_if_ahead(repo: Path) -> str:
    """Push a repository Agent works in, without committing on their behalf."""
    if not (repo / ".git").exists() or not has_remote(repo):
        return "skip"
    code, out = _git(repo, "rev-list", "--count", "@{u}..HEAD")
    if code != 0:
        return f"no upstream ({out[-80:]})"
    ahead = int(out.strip() or 0)
    if ahead == 0:
        return "in sync"
    went, out = push(repo)
    return f"pushed {ahead} commit(s)" if went else f"{ahead} commit(s) not pushed, {out.removeprefix('not tried').lstrip(',: ')}" if out.startswith("not tried") else f"PUSH FAILED: {out}"


AUTO_MEMORY_MIRROR = Path("memory") / "auto-memory"
MIRROR_NOTE = "README.md"


def mirror_auto_memory(home: Path, source: Path | None = None) -> str:
    """Copy the memory that the CLI itself keeps for Agent's sessions into the self tree, so it is committed, pushed
    and indexed with everything else. One way: the source stays the one the CLI reads and writes."""
    engine = active()
    src = source or engine.memory_dir(home)
    dst = home / AUTO_MEMORY_MIRROR
    if not src or not src.is_dir():
        return "no auto-memory"
    dst.mkdir(parents=True, exist_ok=True)
    note = dst / MIRROR_NOTE
    if not note.exists():
        note.write_text(f"# Auto-memory mirror\n\nA copy of `{src}`, which {engine.cli} loads into every session "
                        "(MEMORY.md is the index). The body refreshes it after every breath; edits made here are "
                        "overwritten, so change the source. After a rebuild, copy these files back there.\n",
                        encoding="utf-8")
    names = {p.name for p in src.glob("*.md")}
    changed = 0
    for name in names:
        data = (src / name).read_bytes()
        out = dst / name
        if not out.exists() or out.read_bytes() != data:
            out.write_bytes(data)
            changed += 1
    removed = 0
    for p in dst.glob("*.md"):
        if p.name not in names and p.name != MIRROR_NOTE:
            p.unlink()
            removed += 1
    return f"{len(names)} files, {changed} updated, {removed} removed"


def sync_self(home: Path, label: str = "") -> str:
    msg = f"self: {datetime.now().strftime('%Y-%m-%d %H:%M')}" + (f" · {label}" if label else "")
    try:
        mirror_auto_memory(home)
    except Exception as e:  # noqa: BLE001
        log.warning("auto-memory mirror failed: %s", e)
    try:
        result = commit_and_push(home, msg, patient=True)
    except Exception as e:  # noqa: BLE001
        result = f"sync error: {e}"
    log.info("self sync: %s", result)
    return result


def nightly(home: Path, runtime: Path, repos: Path) -> str:
    try:
        mirrored = mirror_auto_memory(home)
    except Exception as e:  # noqa: BLE001
        mirrored = f"failed: {e}"
    lines = [f"self: {commit_and_push(home, f'self: nightly {datetime.now():%Y-%m-%d}')} (auto-memory {mirrored})"]
    lines.append(f"runtime: {push_if_ahead(runtime)}")       # never committed from here: that would sign for changes nobody has looked at
    if repos.exists():
        for r in sorted(p for p in repos.iterdir() if p.is_dir()):
            lines.append(f"{r.name}: {push_if_ahead(r)}")
    summary = " | ".join(lines)
    log.info("nightly sync: %s", summary)
    return summary


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from body.config import load
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = load()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "nightly"
    if cmd == "self":
        print(sync_self(cfg.home, "manual"))
    else:
        print(nightly(cfg.home, cfg.runtime, cfg.repos))
