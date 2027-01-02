"""Refuse to commit a credential.

Both auto-commit paths run `git add -A` -- `sync.py` after every breath, `apply.py` on applying a
proposal -- so anything sitting in the tree walks into a commit, and an ignore rule that is
slightly too narrow lets a credential file through.

The DETECTOR here is content-based and its reach is total: every staged blob is scanned. The ACTION
is not, and that asymmetry is the whole design. A content detector cannot tell "a credential I am
leaking" from "a document that quotes one", and a working tree is mostly the second kind -- archived
exports, saved web pages, PDFs whose compressed bytes match by chance, documentation carrying
example keys.

So the verdict splits on the signals that do separate them -- whether holding a credential is the FILE'S
PURPOSE, and whether the match can be anything else:

    UNSTAGE   the path is credential-carrier shaped (.env*, *.pem, id_rsa, secrets.json, ...) and something in it has a
              secret's name and a value; or the file begins as a private key does; or it is no text and holds one of
              the body's own keys.
    redact    a text with something in it that can only be a credential (SURE): one of the body's own keys, a private
              key, a token in its maker's exact form. What is committed is a copy with it taken out; the file on disk
              stays as it is, and the match reaches the log.
    report    anything else that matches. It still commits, and the match reaches the log.

That keeps the detector's reach total while reserving the destructive action for the class where it
has no false positives in practice. It matters because unstaging is not a one-off -- the next breath's `add -A`
re-stages the file and the gate unstages it again. A memory file caught by a false positive would
never commit, ever, leaving one log line as the only evidence. That is a worse failure than the one
this prevents.

Only a gate that can't run blocks a commit (GateFailed). Otherwise the offending path leaves the index, or its key
leaves the copy in it, and everything else proceeds.

Known blind spots, stated rather than hidden: in blobs over MAX_BYTES only the body's own keys are looked for;
a credential in a shape none of PATTERNS describes is not seen, nor one that is packed or encoded; and a
carrier-shaped path whose content does not match is left alone, because the gate never acts on a name by itself.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path

from . import paths
from .machine import git

log = logging.getLogger("body.secrets")
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}
KEYS = paths.KEYS                                      # the body's own; nothing that the agent can write is run with them
MAX_BYTES = 2_000_000
LOOK_S = 600                                           # a gate that takes longer is stuck, and nothing is committed
_NAMED_SECRET = re.compile(r"(TOKEN|KEY|SECRET|PASSWORD)$")
_IN_ADDRESS = re.compile(r"\bbot\d{6,}:[A-Za-z0-9_-]{20,}")

PATTERNS = [
    (re.compile(rb"[0-9]{8,12}:[A-Za-z0-9_-]{30,}"), "telegram bot token"),
    # not after a letter: a key starts a token, while long hyphenated words would otherwise match mid-word
    (re.compile(rb"(?<![A-Za-z])sk-[A-Za-z0-9_-]{20,}"), "sk- api key"),
    (re.compile(rb"gh[pousr]_[A-Za-z0-9]{20,}"), "github token"),
    (re.compile(rb"(?i)\b(?:secret|api[_-]?key|password|access[_-]?token)\b\s*[=:]\s*['\"]?[A-Za-z0-9_\-./+]{24,}"),
     "assigned secret"),
]


def _shape(rx: bytes) -> re.Pattern:
    return re.compile(rb"(?<![A-Za-z0-9_-])(?:" + rx + rb")(?![A-Za-z0-9_-])")


# What can be nothing else. A long word with hyphens is not in here, nor the key that a web page shows to everyone
_KEY_EDGE = re.compile(rb"-----(BEGIN|END) (?:[A-Z0-9]{1,20} ){0,4}PRIVATE KEY(?: BLOCK)?-----")
_KEY_LINE = re.compile(rb"[A-Za-z0-9+/=]{24}")
SURE = [
    (re.compile(rb"(?:(?<![A-Za-z0-9_-])|(?<=/bot))[0-9]{8,10}:AA[A-Za-z0-9_-]{33}(?![A-Za-z0-9_-])"), "telegram bot token"),
    (_shape(rb"gh[pousr]_[A-Za-z0-9]{36,251}|github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}"), "github token"),
    (_shape(rb"sk-ant-[a-z]+[0-9]{2}-[A-Za-z0-9_-]{80,}|sk-(?:proj|svcacct|or-v1)-[A-Za-z0-9_-]{40,}|sk-[A-Za-z0-9]{48}"), "api key"),
    (_shape(rb"(?:AKIA|ASIA)(?![A-Z0-9]{9}EXAMPLE)[A-Z0-9]{16}"), "aws key id"),
    (_shape(rb"[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,40}"), "discord bot token"),
    (_shape(rb"syt_[A-Za-z0-9+/=_-]{4,200}_[A-Za-z]{20}_[A-Za-z0-9]{6}"), "matrix token"),
    (_shape(rb"xox[abeoprs]-[0-9]{8,}-[A-Za-z0-9-]{16,}|glpat-[A-Za-z0-9_-]{20,}|npm_[A-Za-z0-9]{36}"), "access token"),
]


class GateFailed(RuntimeError):
    """What is staged could not be looked through, so it must not be committed."""


OWN = "a key of the body's"


def _own() -> list[bytes]:
    """As text is written, and as Windows PowerShell's `>` writes it: two bytes a letter."""
    held = {v for name, v in {**os.environ, **paths.from_file()}.items() if len(v) >= 12 and _NAMED_SECRET.search(name)}
    return [v.encode(e) for v in held for e in ("utf-8", "utf-16-le", "utf-16-be")]


def without_private_keys(blob: bytes) -> tuple[bytes, int]:
    """Step by step from one edge to the next: a pattern for the whole would try each beginning against all that follows it."""
    out, at, n, begun = [], 0, 0, None
    for edge in _KEY_EDGE.finditer(blob):
        if edge[1] == b"BEGIN":
            begun = edge
        elif begun:
            if edge.start() - begun.end() <= 50_000 and _KEY_LINE.search(blob, begun.end(), edge.start()):
                out += [blob[at:begun.start()], b"<private key>"]
                at, n = edge.end(), n + 1
            begun = None
    return b"".join([*out, blob[at:]]), n


def _wide(blob: bytes) -> str:
    """How a text is written that has two bytes to a letter, as Windows PowerShell's `>` writes it; "" for all others."""
    return {b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be"}.get(blob[:2], "")


def without_secrets(blob: bytes) -> tuple[bytes, str]:
    """(the text with whatever is surely a credential taken out, what kinds those were)."""
    kinds = []
    if wide := _wide(blob):
        text, found = without_secrets(blob[2:].decode(wide, "replace").encode("utf-8", "replace"))
        if found:
            blob, kinds = blob[:2] + text.decode("utf-8", "replace").encode(wide), found.split(", ")           # and then as it is: another program may have added to it with one byte a letter
    blob, n = without_private_keys(blob)
    kinds += ["private key"] * bool(n)
    for v in _own():
        if v in blob:
            blob = blob.replace(v, f"<{OWN}>".encode())
            kinds.append(OWN)
    for rx, kind in SURE:
        blob, n = rx.subn(f"<{kind}>".encode(), blob)
        kinds += [kind] * bool(n)
    return blob, ", ".join(dict.fromkeys(kinds))

# A path whose PURPOSE is to hold a credential. Deliberately shape-only: no wildcards on directories,
# no "looks secret-ish" guesswork, nothing that a document about credentials could satisfy.
CARRIER = re.compile(r"""(?ix)
    (^|/) (
        \.env (\.|-|~|$)                     # .env, .env.local, .env.bak-20260920, .env~
      | \.?(secrets?|credentials?) (\.|-|~|$)
      | id_(rsa|ed25519|ecdsa)
      | [^/]*\.(pem|key|p12|pfx|jks|keystore|ppk) (\.|-|~|$)
    ) """)

# Source and prose are never carriers, whatever they are called. `body/secrets.py` -- this file --
# is carrier-shaped by name, and a gate that can untrack its own implementation is a gate that can
# disarm itself. A module with a hard-coded token should be reported and fixed, not silently
# dropped from the index.
NEVER_CARRIER = (".py", ".md", ".rst", ".ipynb")
A_TEMPLATE = re.compile(r"(?i)[.-](example|sample|template|dist)$")
# In a carrier, anything with a secret's name and a value; elsewhere that would be half of all code
_IN_CARRIER = re.compile(rb"(?i)(?:key|token|secret|passw(?:or)?d|credentials?)[\w.-]{0,40}[\"']?[ \t]{0,20}[=:][ \t]{0,20}[\"']?(?![\"'<${\s]|(?:your|change|xxx)[-_a-z]*|none|null|true|false)[^\s\"'#]{8}")


def keyless() -> dict[str, str]:
    """This process's environment without the body's own keys: for git, tests and the like."""
    return {k: v for k, v in os.environ.items() if k not in KEYS}


def redacted(text: str) -> str:
    """The text with this body's own keys taken out: an error message can quote the address or the header it was sent with."""
    for name, v in {**os.environ, **paths.from_file()}.items():
        if len(v) >= 12 and _NAMED_SECRET.search(name) and v in text:
            text = text.replace(v, f"<{name}>")
    return _IN_ADDRESS.sub("bot<token>", text)


def looks_like_secret(blob: bytes) -> str | None:
    """The kind of credential `blob` carries, or None. Bytes in, so binaries are safe to pass."""
    if not blob or len(blob) > MAX_BYTES:
        return None
    for rx, kind in PATTERNS:
        if rx.search(blob):
            return kind
    return looks_like_secret(blob[2:].decode(wide, "replace").encode("utf-8", "replace")) if (wide := _wide(blob)) else None


def is_carrier(path: str) -> bool:
    """Is this path's purpose to hold a credential?"""
    p = path.replace("\\", "/")
    if p.lower().endswith(NEVER_CARRIER):
        return False
    return bool(CARRIER.search(p))


def classify(path: str, blob: bytes) -> tuple[str, str] | None:
    """("unstage"|"redact"|"report", kind), or None when the blob carries nothing."""
    if not blob:
        return None
    if len(blob) > MAX_BYTES:
        return ("unstage", OWN) if any(v in blob for v in _own()) else None
    sure, kind = without_secrets(blob)[1], looks_like_secret(blob)
    if is_carrier(path) and not (sure or kind) and not A_TEMPLATE.search(path) and _IN_CARRIER.search(blob):
        kind = "a secret's name with a value"
    if not (sure or kind):
        return None
    if is_carrier(path) or re.match(rb"\s{0,100}-----BEGIN (?:[A-Z]+ ){0,4}PRIVATE KEY", blob):
        return "unstage", sure or kind
    is_text = b"\0" not in blob or blob[:2] in (b"\xff\xfe", b"\xfe\xff")
    return ("redact", sure) if sure and is_text else ("unstage", sure) if OWN in sure else ("report", sure or kind)


def _git(repo: Path, *args: str, timeout: int = 120, input: bytes | None = None) -> tuple[int, bytes]:
    # stdin=DEVNULL is load-bearing. Inside the MCP tool server stdin is the stdio pipe, and a thread
    # always has a read pending on it; a git child that inherits that handle blocks at startup until
    # the next MCP message arrives, and `timeout` cannot fire meanwhile.
    fed = {"stdin": subprocess.DEVNULL} if input is None else {"input": input}
    p = subprocess.run(git(repo, *args), capture_output=True, timeout=timeout, env={**keyless(), **GIT_ENV}, **fed)
    return p.returncode, p.stdout


def _names(repo: Path, *args: str) -> list[str]:
    code, out = _git(repo, *args)
    if code != 0:
        if args[0] == "diff":
            raise OSError("git can't say what is staged")
        return []
    return [n for n in out.decode("utf-8", "replace").split("\0") if n]


def staged_paths(repo: Path) -> list[str]:
    """What is staged, deletions left out: a deleted path carries no content to scan, and asking git to show
    each one costs one process per path, which stalls a sync when many files are deleted at once."""
    return _names(repo, "diff", "--cached", "--name-only", "-z", "--diff-filter=d")


def _staged(repo: Path) -> Iterator[tuple[str, bytes]]:
    """(path, content) of all that is staged, as the INDEX has it: that is what would be committed, not the worktree copy. One git for
    all of them; a process for each took minutes."""
    row = _names(repo, "diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", "--diff-filter=d")
    yield from _contents(repo, [(path, meta.split()[3]) for meta, path in zip(row[::2], row[1::2]) if not meta.split()[1] == "160000"])      # not a repository in this one


def _contents(repo: Path, held: list[tuple[str, str]]) -> Iterator[tuple[str, bytes]]:
    """(path, content) for each (path, object) that is a file."""
    if not held:
        return
    p = subprocess.Popen(git(repo, "cat-file", "--batch"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={**keyless(), **GIT_ENV})
    late = threading.Timer(LOOK_S, p.kill)
    late.start()
    try:
        for path, blob in held:
            p.stdin.write(blob.encode() + b"\n")
            p.stdin.flush()
            said = p.stdout.readline().split()
            if len(said) != 3:
                raise OSError(f"git can't show {path}")
            size = int(said[2])
            content = p.stdout.read(size + 1)
            if len(content) != size + 1:
                raise OSError(f"git stopped in the middle of {path}")
            if said[1] == b"blob":
                yield path, content[:-1]
    finally:
        late.cancel()
        p.kill()
        p.communicate()


def scan_staged(repo: Path) -> list[tuple[str, str, str]]:
    """[(action, path, kind)] for every staged blob that carries a credential."""
    found = []
    for path, blob in _staged(repo):
        v = classify(path, blob)
        if v:
            found.append((v[0], path, v[1]))
    return found


def in_outgoing(repo: Path, tip: str, remotes: list[str], known: list[str] | None = None) -> list[tuple[str, str]]:
    """[(path, kind)] for each credential in the commits up to `tip` that none of these remotes has yet, whoever made them: the agent commits
    too, and nothing looks through those. Messages and file names count as well. What is only reported on the way into a commit is not held
    against a push. `known`: commits looked through before."""
    new = [tip, "--not", *(f"--remotes={r}" for r in remotes), *(known or [])]
    code, out = _git(repo, "rev-list", "--objects", *new, timeout=LOOK_S)
    also, said = _git(repo, "log", "--format=%B", *new, timeout=LOOK_S)
    if code or also:
        raise GateFailed("git can't say which commits would be pushed")
    rows = [ln.split(" ", 1) for ln in out.decode("utf-8", "replace").splitlines()]
    found = [("the message of a commit", kind)] if (kind := without_secrets(said)[1]) else []
    if kind := without_secrets("\n".join(r[1] for r in rows if len(r) == 2).encode())[1]:
        return [*found, ("the name of a file", kind)]                # and that is not said here
    try:
        for path, blob in _contents(repo, [(r[1], r[0]) for r in rows if len(r) == 2 and r[1]]):
            v = classify(path, blob)
            if v and v[0] != "report":
                found.append((path, v[1]))
    except (OSError, subprocess.SubprocessError) as e:
        raise GateFailed(f"what would be pushed could not be looked through for credentials ({e})") from e
    return found


def _unstage(repo: Path, path: str) -> bool:
    code, _ = _git(repo, "restore", "--staged", "--", path)
    if code != 0:                         # unborn HEAD, or an older git
        code, _ = _git(repo, "rm", "--cached", "-q", "--", path)
    return code == 0


def _redact(repo: Path, path: str) -> bool:
    """Stage a copy of what is staged there, without the credential. The file itself is left alone."""
    code, blob = _git(repo, "show", ":0:" + path)        # `:2:30 a.md` would ask for another stage
    kept, row = _git(repo, "ls-files", "-s", "-z", "--", f":(literal){path}")
    if code or kept or not row:
        return False
    code, made = _git(repo, "hash-object", "-w", "--stdin", input=without_secrets(blob)[0])
    return code == 0 and _git(repo, "update-index", "--cacheinfo", f"{row.split()[0].decode()},{made.strip().decode()},{path}")[0] == 0


def _is_ignored(repo: Path, path: str) -> bool:
    """Would the ignore rules cover this path? `--no-index` is load-bearing: by default
    `git check-ignore` consults the index and answers "not ignored" for anything TRACKED, which is
    every path this is ever asked about. Without it the sweep below can never fire. Measured."""
    return _git(repo, "check-ignore", "-q", "--no-index", "--", path)[0] == 0


def sweep_tracked_carriers(repo: Path) -> list[tuple[str, str, str]]:
    """A carrier that is ALREADY tracked and unchanged is invisible to the staged scan, so it would
    be committed again forever. Take it out of the index (content stays on disk, and in history).

    Only if `.gitignore` already covers it. Untracking a path the next `add -A` will re-add turns
    one leak into an endless delete/add oscillation in the history -- worse than the leak, and this
    gate's whole argument is that a repeating destructive action is the failure to avoid. When the
    path is not ignored it is reported instead, so it reaches the log and can be fixed.

    Reads HEAD, not the index: `git ls-files` lists what is STAGED too, so a carrier that
    scan_staged is about to unstage would also be reported here, as "tracked but not ignored",
    which is false and doubles the log line. Already-committed is what this sweep is about.

    Cheap on purpose: the carrier shape is a string test, so only the handful of paths that pass it
    are ever read."""
    out = []
    for path in _names(repo, "ls-tree", "-r", "-z", "--name-only", "HEAD"):
        if not is_carrier(path):
            continue
        code, blob = _git(repo, "show", ":0:" + path)
        if code != 0 or not (v := classify(path, blob)):
            continue
        kind = v[1]
        if not _is_ignored(repo, path):
            out.append(("report", path, kind + ", tracked but not ignored"))
        elif _git(repo, "rm", "--cached", "-q", "--", path)[0] == 0:
            out.append(("untrack", path, kind))
    return out


def refuse_staged(repo: Path) -> tuple[list[tuple[str, str, str]], str]:
    """The gate. Call between `git add -A` and `git commit`.

    Unstages every staged carrier, untracks every already-tracked one, leaves everything else
    staged. Returns (findings, summary) where summary is "" when there is nothing to say -- a gate
    that speaks on every commit stops being read.

    An unstaged carrier that is not covered by `.gitignore` will be re-staged by the next breath's
    `add -A` and unstaged again, every breath, with a WARNING each time. That repetition is correct
    and is the point: the credential is still sitting in the tree, and the noise stops when it is
    removed or ignored."""
    try:
        found = sweep_tracked_carriers(repo) + scan_staged(repo)
    except (OSError, subprocess.SubprocessError) as e:
        raise GateFailed(f"what is staged in {repo} could not be looked through for credentials ({e})") from e
    acted, reported = [], []
    for action, path, kind in found:
        if action == "untrack":
            acted.append((path, kind))
            log.warning("credential gate: untracked %s (%s)", path, kind)
        elif action == "unstage":
            if _unstage(repo, path):
                acted.append((path, kind))
                log.warning("credential gate: unstaged %s (%s)", path, kind)
            else:
                raise GateFailed(f"{path} holds a credential ({kind}), and could not be unstaged")
        elif action == "redact":
            if _redact(repo, path) or _unstage(repo, path):
                acted.append((path, kind))
                log.warning("credential gate: %s holds a credential (%s); it is not in what is committed", path, kind)
            else:
                raise GateFailed(f"{path} holds a credential ({kind}), which could not be taken out")
        else:
            reported.append((path, kind))
            log.warning("credential gate: %s matches (%s); committing it anyway", path, kind)
    bits = []
    if acted:
        bits.append("pulled " + ", ".join(f"{p} ({k})" for p, k in acted[:3])
                    + (f" +{len(acted) - 3} more" if len(acted) > 3 else ""))
    if reported:
        bits.append(f"{len(reported)} flagged, committed ({reported[0][0]}: {reported[0][1]}"
                    + (", ..." if len(reported) > 1 else "") + ")")
    return found, ("credentials: " + "; ".join(bits) if bits else "")
