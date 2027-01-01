"""Proposals: Agent asks Operator for what only Operator can give; Operator answers with one word, or in prose.

Files live in <home>/proposals/runtime/<id>.md with a small header. States: open, approved (Operator
said ok; the body applies it at its next gap between breaths, or Agent/Operator by hand), later
(snoozed), applied (moved to applied/), declined (moved to declined/).

What the poller settles by itself, without waking Agent (bookkeeping): `ok <id>`, `no <id>`,
`later <id>`, `applied <id>`, and the same verbs with the word proposal(s) ("yes to both proposals").
What it settles AND still hands to Agent as conversation: decline/later with all/both/them, a bare
`declined`, and prose whose first sentence says no or later and which names a proposal
("decline 0907-x, I think"). Everything else is
conversation: `ok cool`, `yes please`, `no worries` never touch a proposal. Doubtful cases are left
to Agent, who has settle_proposal for them.

A sentence can take a yes back, but never give one: "I like the proposal for the landlord, go ahead" is about
something else. A yes names the proposal by its id. Without one ("ok proposal") it counts only while a single proposal waits.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from . import approvals

_VERB = r"ok|okay|yes|approve|approved|no|decline|declined|later|applied|done"
_TAIL = r"[\s.!,;:)\u2600-\u27BF\U0001F300-\U0001FAFF\uFE0F]*"     # trailing punctuation or emoji
_GROUP = (r"(?:all|both|them|these|those|proposals?|the\s+proposals?|"
          r"(?:all|both)\s+(?:of\s+)?(?:them|these|those|proposals|the\s+proposals?))")
VERDICT_RE = re.compile(rf"^\s*({_VERB})[,:]?\s+([\w][\w-]{{2,40}}){_TAIL}$", re.I)
GROUP_RE = re.compile(rf"^\s*({_VERB})[,:]?\s+(?:to\s+|on\s+)?{_GROUP}{_TAIL}$", re.I)
BARE_RE = re.compile(rf"^\s*(approve|approved|decline|declined){_TAIL}$", re.I)
ID_RE = re.compile(r"\b(?!\d{4}-\d{2}-\d{2}\b)(\d{4}-[a-z0-9][a-z0-9-]{2,40})\b", re.I)
ID_SHAPE = re.compile(r"^(?!\d{4}-\d{2}-\d{2}$)\d{4}-[\w-]{3,}$")      # as create() makes them; no word is one
PID = re.compile(r"\w[\w-]*")                # nothing that is more than a name to a file system
STATUS_RE = re.compile(r"^status:\s*(\w+)", re.M)
_PROPOSAL_WORD = re.compile(r"\bproposals?\b", re.I)
_TARGET = re.compile(r"\b(?:proposals?|both|all|them|it|those|these|that)\b", re.I)
_DECLINE = re.compile(r"\b(?:decline[ds]?|reject(?:ed|s)?|veto(?:ed)?|"
                      r"(?:don'?t|do\s+not|not|won'?t|can'?t|cannot|shouldn'?t)\s+(?:approve|apply|implement|accept|want)|"
                      r"not\s+approved|no\s+go)\b", re.I)
_LATER = re.compile(r"\b(?:later|not\s+now|not\s+yet|tomorrow|hold\s+off|sleep\s+on|next\s+week|in\s+the\s+morning|"
                    r"when\s+i\s+get\s+back)\b", re.I)
_OUTCOME = {"ok": "approved", "okay": "approved", "yes": "approved", "approve": "approved", "approved": "approved",
            "no": "declined", "decline": "declined", "declined": "declined", "later": "later",
            "applied": "applied", "done": "applied"}
_NOTE = {"approved": "Operator said ok; awaiting application", "declined": "Operator said no",
         "later": "Operator will come back to it", "applied": "applied"}
_CANDIDATES = {"approved": ("open", "later"), "declined": ("open", "later", "approved"),
               "later": ("open", "approved"), "applied": ("open", "later", "approved")}


def _dir(home: Path) -> Path:
    d = home / "proposals" / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:28] or "proposal"


def create(home: Path, title: str, body: str, needs: str = "operator") -> tuple[str, Path]:
    d = _dir(home)
    now = datetime.now()
    base = f"{now.strftime('%m%d')}-{_slug(title)}"
    pid, n = base, 2
    while (d / pid).exists() or any((f / f"{pid}.md").exists() for f in (d, d / "applied", d / "declined")):       # a folder too: its files are not of this one
        pid = f"{base}-{n}"
        n += 1
    text = (f"# {title.strip()}\n\nid: {pid}\ncreated: {now.isoformat(timespec='minutes')}\nstatus: open\n"
            f"needs: {needs}\n\n{body.strip()}\n")
    path = d / f"{pid}.md"
    path.write_text(text, encoding="utf-8")
    return pid, path


def find(home: Path, pid: str) -> Path | None:
    if not PID.fullmatch(pid):
        return None
    d = _dir(home)
    for folder in (d, d / "applied", d / "declined"):
        p = folder / f"{pid}.md"
        if p.exists():
            return p
    return None


def _set_status(path: Path, status: str, note: str) -> None:
    text = path.read_text(encoding="utf-8")
    stamp = f"{status} ({datetime.now().strftime('%Y-%m-%d %H:%M')}: {note})"
    if STATUS_RE.search(text):
        text = STATUS_RE.sub(lambda _m: f"status: {stamp}", text, count=1)   # Operator's words may hold a backslash
    else:
        text = text.replace("\n\n", f"\nstatus: {stamp}\n\n", 1)
    path.write_text(text, encoding="utf-8")


def record_verdict(home: Path, pid: str, outcome: str, note: str) -> tuple[str, str]:
    """Set one proposal's status to `outcome` (approved, declined, later, applied) and move its file
    where that state lives. Returns (pid, outcome), or (pid, "no such proposal")."""
    path = find(home, pid)
    if not path:
        return pid, "no such proposal"
    d = _dir(home)
    if outcome == "approved" and path.parent.name == "applied":
        return pid, "applied already"
    if outcome == "approved":
        _set_status(path, "approved", note)
        if path.parent != d:
            path.rename(d / path.name)
    elif outcome == "declined":
        _set_status(path, "declined", note)
        (d / "declined").mkdir(exist_ok=True)
        path.rename(d / "declined" / path.name)
    elif outcome == "later":
        _set_status(path, "later", note)
    else:
        _set_status(path, "applied", note)
        (d / "applied").mkdir(exist_ok=True)
        path.rename(d / "applied" / path.name)
    return pid, outcome


def _candidates(home: Path, outcome: str, state_dir: Path | None = None) -> list[Path]:
    """The proposals a verdict without an id applies to: those a change to `outcome` makes sense for, and for a yes only
    those that Operator has been sent. One that merely lies there can't be what they meant."""
    d = _dir(home)
    want = _CANDIDATES[outcome]
    return [p for p in sorted(d.glob("*.md")) if ID_SHAPE.match(p.stem) and status_of(p) in want
            and (outcome != "approved" or state_dir is None or approvals.was_told(state_dir, p.stem))]


def _first_sentence(text: str) -> str:
    return re.split(r"[.!?\n]+", text.strip(), maxsplit=1)[0]


def _prose_verdict(text: str) -> str | None:
    """declined / later from a sentence in Operator's words, or None. Deliberately narrow: the message must name a
    proposal (the word, or an id), and the first sentence must carry the verdict. Anything else stays conversation;
    Agent reads it and can settle it."""
    if not (_PROPOSAL_WORD.search(text) or ID_RE.search(text)):
        return None
    first = _first_sentence(text)
    names_one = _PROPOSAL_WORD.search(first) or ID_RE.search(first) or _TARGET.search(first)
    if _LATER.search(first) and names_one:
        return "later"
    if _DECLINE.search(first) and names_one:
        return "declined"
    return None


def _settled(home: Path, pid: str, outcome: str, note: str, state_dir: Path | None, heard: tuple[str, int | None] | None) -> tuple[str, str]:
    """`state_dir`: the message is Operator's own, so an approval in it goes on record there (body/approvals.py)."""
    path = find(home, pid)
    if state_dir and path and outcome != "approved":
        approvals.withdraw(state_dir, path.stem)
    if outcome == "approved" and state_dir and path and path.parent.name != "applied":
        why = approvals.give(state_dir, path.stem, _dir(home) / path.stem, heard)
        if why:
            return pid, why
    return record_verdict(home, pid, outcome, note)


def settle_all(home: Path, message: str, state_dir: Path | None = None, heard: tuple[str, int | None] | None = None) -> tuple[list[tuple[str, str]], bool]:
    """Every verdict in `message`, applied. Returns ([(pid, outcome), ...], bookkeeping_only).
    An empty list means the message holds no verdict. bookkeeping_only is True when the message is
    nothing but a verdict with an id or the word proposal (`ok 0907-x`, `yes to both proposals`):
    the body records it and Agent is not woken. Otherwise Agent should still see it as conversation.
    `heard` is the channel and the message's place in the chat there (body/approvals.py)."""
    text = (message or "").strip()
    if not text:
        return [], False
    m = VERDICT_RE.match(text)
    if m:
        verb, token = m.group(1).lower(), m.group(2)
        outcome = _OUTCOME[verb]
        if ID_SHAPE.match(token):
            return [_settled(home, token, outcome, _NOTE[outcome], state_dir, heard) if find(home, token) else (token, "no such proposal")], True
        # `ok cool`, `yes please`, `no worries`: conversation, handled below
    m = GROUP_RE.match(text) or BARE_RE.match(text)
    if m:
        verb, named = m.group(1).lower(), bool(_PROPOSAL_WORD.search(text))
        if named or verb in ("decline", "declined", "later"):
            outcome = _OUTCOME[verb]
            targets = _candidates(home, outcome, state_dir)
            if not targets:
                return [], False
            if outcome == "approved" and state_dir and len(targets) > 1:
                return [(t.stem, f"{approvals.NOT_YET}, because {len(targets)} of them wait and your yes didn't say which") for t in targets], named
            return [_settled(home, t.stem, outcome, _NOTE[outcome], state_dir, heard) for t in targets], named
        # `ok both`, `yes all`, `no both`: a plain answer to whatever was asked; conversation
    outcome = _prose_verdict(text)
    if not outcome:
        return [], False
    note = f"Operator: {' '.join(text.split())[:140]}"
    ids = [i for i in dict.fromkeys(ID_RE.findall(text)) if find(home, i)]
    if ids:
        return [_settled(home, i, outcome, note, state_dir, heard) for i in ids], False
    targets = _candidates(home, outcome, state_dir)
    if not targets:
        return [], False
    return [_settled(home, t.stem, outcome, note, state_dir, heard) for t in targets], False


def settle(home: Path, message: str, state_dir: Path | None = None) -> tuple[str, str] | None:
    """The first verdict in `message`, applied (all of them are). None if it holds none."""
    results, _ = settle_all(home, message, state_dir)
    return results[0] if results else None


def status_of(path: Path) -> str:
    m = STATUS_RE.search(path.read_text(encoding="utf-8", errors="replace"))
    return (m.group(1).lower() if m else "open")


def _has_files(d: Path, stem: str) -> bool:
    """Does this proposal carry replacement files? apply.py can only act on one that does."""
    folder = d / stem
    return folder.is_dir() and any(f.is_file() and f.name != ".attempted" for f in folder.rglob("*"))


def summary(home: Path) -> dict:
    d = home / "proposals" / "runtime"
    out = {"open": [], "approved": [], "stalled": [], "later": [], "applied": 0, "declined": 0}
    if not d.exists():
        return out
    for p in sorted(d.glob("*.md")):
        if p.name.lower() == "readme.md":
            continue
        st = status_of(p)
        if st == "approved" and not _has_files(d, p.stem):
            out["stalled"].append(p.stem)      # approved, but there is nothing for apply.py to do
            continue
        out.setdefault(st if st in out else "open", []).append(p.stem)
    out["applied"] = len(list((d / "applied").glob("*.md"))) if (d / "applied").exists() else 0
    out["declined"] = len(list((d / "declined").glob("*.md"))) if (d / "declined").exists() else 0
    return out


def orientation_line(home: Path) -> str | None:
    s = summary(home)
    if not (s["open"] or s["approved"] or s["stalled"] or s["later"] or s["applied"] or s["declined"]):
        return None
    parts = [f"{len(s['open'])} open" + (f" ({', '.join(s['open'][:6])})" if s["open"] else "")]
    if s["approved"]:
        parts.append(f"{len(s['approved'])} approved, awaiting application ({', '.join(s['approved'][:6])})")
    if s["stalled"]:
        parts.append(f"{len(s['stalled'])} approved but carrying no files, so the body cannot apply "
                     f"them ({', '.join(s['stalled'][:6])})")
    if s["later"]:
        parts.append(f"{len(s['later'])} deferred")
    parts.append(f"{s['applied']} applied, {s['declined']} declined")
    return "Proposals to the body: " + "; ".join(parts) + "."


def digest_text(home: Path) -> str | None:
    """A message for Operator listing what still waits. None if nothing does."""
    d = home / "proposals" / "runtime"
    if not d.exists():
        return None
    waiting = []
    for p in sorted(d.glob("*.md")):
        if p.name.lower() == "readme.md":
            continue
        st = status_of(p)
        if st in ("open", "later", "approved"):
            title = p.read_text(encoding="utf-8", errors="replace").splitlines()[0].lstrip("# ").strip()
            waiting.append(f"{p.stem} [{st}] {title}")
    if not waiting:
        return None
    return ("[proposals] Waiting on you:\n" + "\n".join(f"• {w}" for w in waiting)
            + "\nReply `ok <id>`, `no <id>`, `later <id>`, or `applied <id>` (a no or a later also in your own words, naming the "
            "proposal). Files: proposals/runtime/ in the agent's home.")
