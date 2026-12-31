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

    UNSTAGE   the path is credential-carrier shaped (.env*, *.pem, id_rsa, secrets.json, ...), or the file begins as
              a private key does.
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

Known blind spots, stated rather than hidden: blobs over MAX_BYTES are not scanned at all; a
credential in a shape none of PATTERNS describes is not seen; and a carrier-shaped path whose
content does not match is left alone, because the gate never acts on a name by itself.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path

from . import paths
from .machine import git

log = logging.getLogger("body.secrets")
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}
KEYS = {"TELEGRAM_BOT_TOKEN", "AGENT_API_KEY"}        # the body's own; nothing that the agent can write is run with them
MAX_BYTES = 2_000_000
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
SURE = [
    (re.compile(rb"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----[\s\\nr]+[A-Za-z0-9+/=\s\\:,-]{100,}?-----END (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----"),
     "private key"),
    (_shape(rb"[0-9]{8,10}:AA[A-Za-z0-9_-]{33}"), "telegram bot token"),
    (_shape(rb"gh[pousr]_[A-Za-z0-9]{36,251}|github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}"), "github token"),
    (_shape(rb"sk-ant-[a-z]+[0-9]{2}-[A-Za-z0-9_-]{80,}|sk-(?:proj|svcacct|or-v1)-[A-Za-z0-9_-]{40,}"), "api key"),
    (_shape(rb"(?:AKIA|ASIA)(?![A-Z0-9]{9}EXAMPLE)[A-Z0-9]{16}"), "aws key id"),
    (_shape(rb"xox[abeoprs]-[0-9]{8,}-[A-Za-z0-9-]{16,}|glpat-[A-Za-z0-9_-]{20,}|npm_[A-Za-z0-9]{36}"), "access token"),
]


class GateFailed(RuntimeError):
    """What is staged could not be looked through, so it must not be committed."""


def _own() -> list[bytes]:
    return [v.encode() for name, v in {**os.environ, **paths.from_file()}.items() if len(v) >= 12 and _NAMED_SECRET.search(name)]


def without_secrets(blob: bytes) -> tuple[bytes, str]:
    """(the text with whatever is surely a credential taken out, what kinds those were)."""
    kinds = []
    for v in _own():
        if v in blob:
            blob = blob.replace(v, b"<a key of the body's>")
            kinds.append("a key of the body's")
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
    return None


def is_carrier(path: str) -> bool:
    """Is this path's purpose to hold a credential?"""
    p = path.replace("\\", "/")
    if p.lower().endswith(NEVER_CARRIER):
        return False
    return bool(CARRIER.search(p))


def classify(path: str, blob: bytes) -> tuple[str, str] | None:
    """("unstage"|"redact"|"report", kind), or None when the blob carries nothing."""
    if not blob or len(blob) > MAX_BYTES:
        return None
    sure, kind = without_secrets(blob)[1], looks_like_secret(blob)
    if not (sure or kind):
        return None
    if is_carrier(path) or re.match(rb"\s*-----BEGIN (?:[A-Z]+ )*PRIVATE KEY", blob):
        return "unstage", sure or kind
    return ("redact", sure) if sure and b"\0" not in blob else ("report", sure or kind)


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


def scan_staged(repo: Path) -> list[tuple[str, str, str]]:
    """[(action, path, kind)] for every staged blob that carries a credential. Reads the INDEX copy
    (`git show :path`), which is what would be committed, not the worktree copy."""
    found = []
    for path in staged_paths(repo):
        code, blob = _git(repo, "show", ":" + path)
        if code != 0 or not blob:
            continue                      # a path git cannot show: a repository in this one, or nothing in it
        v = classify(path, blob)
        if v:
            found.append((v[0], path, v[1]))
    return found


def _unstage(repo: Path, path: str) -> bool:
    code, _ = _git(repo, "restore", "--staged", "--", path)
    if code != 0:                         # unborn HEAD, or an older git
        code, _ = _git(repo, "rm", "--cached", "-q", "--", path)
    return code == 0


def _redact(repo: Path, path: str) -> bool:
    """Stage a copy of what is staged there, without the credential. The file itself is left alone."""
    code, blob = _git(repo, "show", ":" + path)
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
        code, blob = _git(repo, "show", ":" + path)
        if code != 0:
            continue
        kind = looks_like_secret(blob)
        if not kind:
            continue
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
