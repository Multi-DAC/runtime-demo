"""Whose yes it was, and to what.

A proposal lies in the agent's home, where the agent writes, so its status line proves nothing: a page it has read could
have talked it into `status: approved`. What lets a change into the body is the record here, in the state folder, which
the guard keeps the agent out of. It is made only when a message of Operator's own says `ok <id>`, and it holds a digest
of the files as they are at that moment. A yes counts only for the files that a message to Operator named, only when that
message arrived, and only when the yes came after it. It is used up by one attempt: it can't be brought out again.

AGENT_MAY_PASS_ON_APPROVALS=1 takes the agent's word for it (settle_proposal), for an Operator who prefers that."""
from __future__ import annotations

import difflib
import hashlib
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import paths, store

FILE = "approvals.json"
ATTEMPTED = ".attempted"
NOT_CARRIED = (ATTEMPTED, ".replaces.json")
NOT_YET = "NOT approved yet"
# What may change without a note. All else keeps the agent in bounds, or runs where the bounds are kept: a new file is among that.
ORDINARY = ("docs/", "body/boot.py", "body/daylog.py", "body/midbreath.py", "body/outage.py", "body/owed.py", "body/scheduler.py", "body/transcribe.py",
            "body/usage.py", "body/voice.py", "memory_mcp/dense_client.py", "memory_mcp/dense_worker.py", "memory_mcp/embed.py", "memory_mcp/index.py",
            "memory_mcp/telegram_html.py", "scripts/reindex.py", "scripts/recall_battery.py", "scripts/status.py", "scripts/summarize_days.py",
            "scripts/transcribe_archive.py")


def carried(folder: Path) -> list[str]:
    """The files a proposal would put into the body, as runtime-relative paths."""
    if not folder.is_dir():
        return []
    return sorted(f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file() and f.name not in NOT_CARRIED)


def look(folder: Path) -> tuple[str, str]:
    """(a digest, the files in a few words), both from one look: of the names and contents of all that is in the folder, the note of what
    it replaces too. The digest is "" when it carries nothing."""
    held = {f.relative_to(folder).as_posix(): f.read_bytes() for f in sorted(folder.rglob("*")) if f.is_file() and f.name != ATTEMPTED} if folder.is_dir() else {}
    names = [n for n in held if Path(n).name not in NOT_CARRIED]
    if not names:
        return "", "it carries no files, so a yes changes nothing in the runtime"
    h = hashlib.sha256()
    for name, body in sorted(held.items()):
        h.update(f"{name}\0{len(body)}\0".encode() + body)
    return h.hexdigest(), _in_words(names)


def digest(folder: Path) -> str:
    return look(folder)[0]


def said_of(folder: Path) -> str:
    return look(folder)[1]


def visible(text: str) -> str:
    """With every character that is not seen spelled out. One of them can turn a line round, so that it reads as something else than it does."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp") else f"<U+{ord(c):04X}>" for c in text)


def changes(old: Path, new: Path) -> list[str]:
    """Every line in which one file differs from another, made here from the files themselves: the agent's own account of it proves nothing."""
    def lines(p: Path) -> list[str] | None:
        if not p.is_file():
            return []
        try:
            return p.read_bytes().decode("utf-8").removesuffix("\n").split("\n")          # at nothing else: what splits a line for one program doesn't for another
        except UnicodeDecodeError:
            return None
    a, b = lines(old), lines(new)
    if a is None or b is None:
        return [f"(not text: {new.stat().st_size} bytes, sha256 {hashlib.sha256(new.read_bytes()).hexdigest()})"]
    found = difflib.unified_diff(a, b, "as it is" if old.is_file() else "(no such file yet)", "as it would be", lineterm="", n=3)
    return [visible(ln.removesuffix("\r")) for ln in found] or ["(no difference)"]


def whole(page: Path) -> str:
    """A proposal with every line that it would change, as text to read."""
    folder, out = page.parent / page.stem, [visible(page.read_text(encoding="utf-8", errors="replace")).rstrip()]
    for n in carried(folder):
        out += ["", "=" * 8 + f" {visible(n)}" + (" (the agent's limits, or code that runs outside them)" if watched(n) else ""), *changes(paths.runtime() / n, folder / n)]
    return "\n".join(out) + "\n"


def shadows(name: str) -> bool:
    """Whether Python would read this file in place of one of its own modules: `json.py`, or anything in a folder `json`."""
    first, _, rest = name.casefold().partition("/")
    parts = [first.removesuffix(".py"), *([rest.partition("/")[0].removesuffix(".py")] if first in ("hooks", "scripts", "tests") else [])]
    return any(p in sys.stdlib_module_names for p in parts)


def watched(name: str) -> bool:
    """Whether it is part of what keeps the agent in bounds, or runs beside it."""
    low = name.casefold()
    return not (low.startswith(ORDINARY[0]) or low in ORDINARY or "/" not in low and low.endswith(".md"))


def _in_words(names: list[str]) -> str:
    """All of them, however many: what isn't named here has not been shown."""
    names = [n if n.isprintable() else repr(n) for n in sorted(names, key=lambda n: (not watched(n), n))]
    watch = [n for n in names if watched(n)]
    return (f"{len(names)} file(s): {', '.join(names)}"
            + (f". NOTE: {'the first ' + str(len(watch)) if 1 < len(watch) < len(names) else 'all' if len(watch) > 1 else watch[0]} "
               f"{'keep' if len(watch) > 1 else 'keeps'} the agent in bounds, or run{'s' if len(watch) == 1 else ''} where the bounds are kept" if watch else ""))


def _change(state_dir: Path, pid: str, **what) -> None:
    with store.changing(state_dir / FILE, {}) as all_:          # the body and the tool server both write here
        all_[pid] = {**all_.get(pid, {}), **what}


def _of(state_dir: Path, pid: str) -> dict:
    return store.read_json(state_dir / FILE, {}).get(pid, {})


Send = Callable[[str, tuple[str, ...]], tuple[str, int] | None]


def tell(state_dir: Path, pid: str, folder: Path, send: Send, text: str, then: str = "", only: str | None = None) -> bool:
    """Send Operator `text` with all the files named under it. `send(text, answers)` returns the channel and the place that the message has in the
    chat there, or None when it did not arrive where a yes counts; then they have been told nothing. `only`: the digest of the files that they
    have just been shown; if the files are others by now, nothing is sent."""
    now, said = look(folder)
    if only is not None and now != only:
        return False
    more = f"\n/show {pid} sends every line of it." if now and only is None else ""
    at = send(f"{text.strip()}\nWhat it would change, as the runtime reads it: {said}.\n{then or f'Reply: ok {pid} · no {pid} · later {pid}{more}'}",
              tuple(f"{word} {pid}" for word in ("ok", "no", "later")))
    if at is None:
        return False
    row = _of(state_dir, pid)
    _change(state_dir, pid, told=now, told_in={**(row.get("told_in", {}) if row.get("told") == now else {}), at[0]: at[1]})
    return True


def was_told(state_dir: Path, pid: str) -> bool:
    """Whether Operator has been sent this proposal at all."""
    return "told" in _of(state_dir, pid)


def give(state_dir: Path, pid: str, folder: Path, heard: tuple[str, int | None] | None = None) -> str | None:
    """Operator has said yes, on the channel and at the place in the chat that `heard` names; no place when it isn't certain that they wrote it.
    None when the yes is on record; otherwise why it isn't. The caller then tells them of what lies there now."""
    now, row = digest(folder), _of(state_dir, pid)
    if now and now != row.get("told"):
        return f"{NOT_YET}, because " + ("its files have changed since it was sent to you" if row.get("told") else "you had not been told which files it carries")
    if now and heard is not None:
        channel, place = heard
        if place is None:
            return f"{NOT_YET}, because what comes that way can't be proven to be from you"
        if channel not in row.get("told_in", {}):
            return f"{NOT_YET}, because its files were named to you elsewhere, and a yes counts only where you could see them"
        if place <= row["told_in"][channel]:
            return f"{NOT_YET}, because your yes came before the message that named its files"
    _change(state_dir, pid, approved=now, at=datetime.now().isoformat(timespec="seconds"))
    return None


def withdraw(state_dir: Path, pid: str) -> None:
    """The yes no longer stands: Operator has said something else, or it has been used."""
    if _of(state_dir, pid).get("approved"):
        _change(state_dir, pid, approved="")


def given(state_dir: Path, pid: str, folder: Path) -> bool:
    """Whether Operator approved exactly this."""
    if paths.ruled("AGENT_MAY_PASS_ON_APPROVALS", "0").strip().lower() in ("1", "true", "yes", "on"):
        return True
    now = digest(folder)
    return bool(now) and _of(state_dir, pid).get("approved") == now


def ask(state_dir: Path, pid: str, folder: Path, send: Send) -> bool:
    """Ask Operator about a proposal that is marked approved and was not approved by them: once for each state of its files."""
    now = digest(folder)
    if _of(state_dir, pid).get("asked") == now or not tell(
            state_dir, pid, folder, send, f"[runtime] Proposal {pid} is marked as approved, but not by an `ok {pid}` of yours.",
            f"Reply `ok {pid}` to have it applied, or `no {pid}`."):
        return False
    _change(state_dir, pid, asked=now)
    return True
