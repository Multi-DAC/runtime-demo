"""Compose the orientation that opens a session. Measured now, small, no gauges.

Target: under ~3,000 tokens. Everything here is either measured at call time or a pointer
to a file Agent can read. Nothing here is a stamp that can rot. Much of it can be switched off for a mind that looks
for itself (body/parts.py).
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
if str(RUNTIME) not in sys.path:
    sys.path.insert(0, str(RUNTIME))

from body import bearings, checks, engines, manner, outcomes, overlooked, parts, paths, projects, skills, standing  # noqa: E402
from body.machine import git  # noqa: E402
from body.secrets import keyless  # noqa: E402
from memory_mcp import index  # noqa: E402

HANDOFF_LONG = 20000   # never truncated; above this the orientation just notes the size
TIMELINE_DAYS = 7

LOOK_FIRST = ("What you know of Operator is in your memory, not in your head. Before you advise them, or plan or decide something for them, call search_memory for "
              "what they have, do, can't do or have settled about it, in two or three wordings. What is usual may not be so for them.")

EASIER = ("What you find out the hard way, find out once. Before work that you may have done before, look whether one of your skills is for it. When one that you opened "
          "was wrong or left something out, put that right in its file before the breath ends. When something took several tries, or has come back a third time, "
          "keep how it goes with keep_skill, and let a script beside it do what is the same each time.")
EASIER_NOW = ("And before this session closes, one look back. Did something in it take several tries, or did you do it for the third time, and will it come back? Then make it easier "
              "for the one who does it next, while you still know how it goes: a skill (keep_skill) with a script for what is the same each time, a line put right in a skill you have, "
              "a wake-up that brings it by itself, or a proposal where the body was in the way. One or two things at most; if nothing will come back, nothing.")

FIRST_DAYS = ("## The first days\nYou and Operator don't know each other yet. In the talk, and not as a list of questions, find out what they would like to have from you, what they do, when "
              "they don't want to hear from you, and what you are not to do without asking. Be of use early: one small real thing done today tells them more than a plan. What you "
              "learn you lose tonight unless it is written down, so write it down at once: about them with `remember`, a rule of theirs in memory/standing.md, who you are to be in "
              "identity/. What they want regularly becomes an entry in drives.json or a wake-up that repeats, and not a promise.")

ON_RECORD = ("And before it closes: what was promised, decided, corrected or learnt in it lives on only if it is on record. Go through the day. Write down what isn't yet: a promise with "
             "`promise`, a decision or a question of longer work with `project_note`, a fact or a correction with `remember`, a rule of Operator's in memory/standing.md, and `settle` what is done. "
             "What is on record already, leave.")
NEW_MIND = "## Where things stand\nAnother mind has taken over from {was}, so here is what is on record. `where_things_stand` shows it at any time, and with `about` all of one matter."

# "Since the handoff": the daily log between the handoff's writing and now, so a session that opens
# (or compacts) mid-day knows what the handoff can't. The log itself stays whole; this is an extract.
SINCE_OPERATOR_CHARS = 5000     # Operator's words get their own budget, kept first
SINCE_OTHER_CHARS = 3000
SINCE_OPERATOR_ENTRY = 600
SINCE_OTHER_ENTRY = 300
SINCE_MAX_HOURS = 36           # a handoff older than this: show the last 24 hours instead
LOG_ENTRY = re.compile(r"^\*\*(\d{2}:\d{2}:\d{2})\*\* — (.+?): ?(.*)$")


def compose(now: datetime | None = None, after_compaction: bool = False, mind: str = "") -> str:
    """The orientation, for the one that is asked now (`mind`; else the one that is chosen). After a compaction the handoff is not repeated (the compaction summary is newer
    than it) and the wake-time sections (resurfacing, timeline, index) are left out."""
    now = now or datetime.now()
    home, state, engine = paths.home(), paths.state(), engines.active()
    dn = index.day_number(now.date())
    title = "Orientation after compaction" if after_compaction else "Orientation"
    lines = [f"# {title} — measured {now.strftime('%A %Y-%m-%d %H:%M')} · Day {dn} (Day 0 = {index.EPOCH})", ""]

    # session
    sp = state / "session.json"
    if sp.exists():
        try:
            s = json.loads(sp.read_text(encoding="utf-8"))
            if s.get("id"):
                lines.append(f"Session {s['id'][:8]} opened {s.get('started_at', '?')[:16]}; breaths so far: {s.get('breaths', 0)}.")
        except json.JSONDecodeError:
            pass
    hist = state / "sessions.jsonl"
    if hist.exists():
        try:
            last = json.loads(hist.read_text(encoding="utf-8").splitlines()[-1])
            lines.append(f"Previous session closed {last.get('closed_at', '?')[:16]} ({last.get('reason', '?')}), {last.get('breaths', 0)} breaths.")
        except (json.JSONDecodeError, IndexError):
            pass

    # unanswered, caps, rest
    last_started = None
    try:
        from body.state import State
        with State(state) as db:
            pend = db.unanswered()
            if pend:
                lines.append(f"Unanswered messages from Operator: {len(pend)} (they arrive next).")
            snooze = db.get("snooze_until")
            if snooze and snooze > now.isoformat():
                lines.append(f"Usage cap: drives snoozed until {snooze[:16]}.")
            rest = db.get("rest_until")
            if rest and rest > now.isoformat():
                lines.append(f"You are resting until {rest[:16]} ({db.get('rest_reason', '')}); drives hold, messages and your wake-ups still come.")
    except Exception:  # noqa: BLE001
        pass
    if hist.exists():
        try:
            last_started = json.loads(hist.read_text(encoding="utf-8").splitlines()[-1]).get("started_at")
        except (json.JSONDecodeError, IndexError):
            pass

    # what changed in the body while you were away (only once there is a "last session" to compare with)
    changes = _runtime_changes(RUNTIME, last_started) if last_started else []
    if changes:
        lines.append("")
        lines.append("## The body changed since your last session (commits to agent-runtime; your own proposals are named)")
        lines.extend(f"- {c}" for c in changes)
    others = _home_changes(home, last_started) if last_started else []
    if others:
        lines.append("")
        lines.append("## Your home changed since your last session (commits you did not make)")
        lines.extend(f"- {c}" for c in others)

    # proposals
    try:
        from body.proposals import orientation_line
        pl = orientation_line(home)
        if pl:
            lines.append(pl)
    except Exception:  # noqa: BLE001
        pass

    # the sign-in only Operator can renew
    try:
        from body.outage import signin_notice
        from body.state import State
        with State(state) as db:
            notice = signin_notice(db.get("signin_ends"), now)
        if notice:
            lines.append(f"{notice[1]}; only Operator can renew it ({engine.SIGN_IN}), and the body tells Operator as it nears.")
    except Exception:  # noqa: BLE001
        pass

    # handoff: whole at wake; after a compaction only where it is, since the summary is newer
    hp = home / "memory" / "handoff.md"
    handoff_at = datetime.fromtimestamp(hp.stat().st_mtime) if hp.exists() else None
    lines.append("")
    if handoff_at and after_compaction:
        lines.append(f"## Handoff\nmemory/handoff.md, written {handoff_at.strftime('%a %H:%M')} ({_ago(now - handoff_at)} ago), "
                     "is not repeated after a compaction: your summary above is newer. Read it if the summary leaves a gap.")
    elif handoff_at:
        text = hp.read_text(encoding="utf-8", errors="replace").strip()
        note = f"; {len(text):,} chars, long" if len(text) > HANDOFF_LONG else ""
        lines.append(f"## Handoff (memory/handoff.md, written {_ago(now - handoff_at)} ago{note})")
        lines.append(text)
    else:
        lines.append("## Handoff\n(none written yet)")
        if parts.on("first_talk") and new_here(home, state, now):
            lines += ["", FIRST_DAYS]

    # what is on record, for a mind that wasn't here yesterday: whether it is new, or comes back to what it left some weeks ago
    try:
        if was := changed_from(state, mind, fresh=True):
            lines += ["", NEW_MIND.format(was=was), "", bearings.view(home, state, now)]
    except Exception as e:  # noqa: BLE001
        lines.append(f"(where things stand could not be worked out: {e}; where_things_stand may do it)")

    # what was promised stays until it is settled, whatever the last handoff left out
    if parts.on("promises"):
        try:
            if about := outcomes.owed(home, now.date()):
                lines += ["", *about]
        except Exception as e:  # noqa: BLE001 — one file that somebody has spoilt must not cost the rest of this
            lines.append(f"(your promises, {outcomes.PROMISED.folder.as_posix()}/, could not be read: {e})")

    if parts.on("overlooked") and not after_compaction:
        try:
            if about := overlooked.orientation(home, now.date()):
                lines += ["", *about]
        except Exception as e:  # noqa: BLE001
            lines.append(f"({overlooked.FILE.as_posix()} could not be read: {e})")

    # the long work, after a compaction too: the handoff is of one day, and a summary forgets first what did not work
    if parts.on("projects"):
        try:
            if about := projects.orientation(home, now):
                lines += ["", *about]
        except Exception as e:  # noqa: BLE001
            lines.append(f"(your projects, {projects.FOLDER.as_posix()}/, could not be read: {e})")

    # what Operator wants kept to: after a compaction too, for a summary seldom keeps the words
    held, back = standing.read(home)
    if parts.on("look_first"):
        lines += ["", LOOK_FIRST]
    if parts.on("make_easier"):
        lines += ["", EASIER]
    if held and parts.on("standing"):
        lines += ["", "## What Operator wants you to keep to (memory/standing.md)", held,
                  f"(A rule that Operator takes back is not deleted: it goes below `## {standing.BACK}` in that file, with the day and why.{' Some are there.' if back else ''})"]

    if parts.on("manner"):
        lines += manner.section(home, mind or parts.mind())

    # the daily log since the handoff was written
    try:
        if not parts.on("since_handoff"):
            lines += ["", f"The day's log, which the body writes as things happen: memory/{now.date().isoformat()}.md."]
        since = handoff_at if handoff_at and now - handoff_at <= timedelta(hours=SINCE_MAX_HOURS) else now - timedelta(hours=24)
        if parts.on("since_handoff"):
            lines.append("")
            lines.extend(since_handoff(home, since, now, handoff_at is not None and since == handoff_at))
    except Exception as e:  # noqa: BLE001
        lines.append(f"(the daily log since the handoff could not be read: {e})")

    if after_compaction:
        return "\n".join(lines)

    # what stopped being so, and what can be seen by now of what was expected
    for on, what, find in ((parts.on("self_check"), "the checks of your memories", lambda: checks.orientation(home, state)),
                           (parts.on("outcomes"), "what you expected", lambda: outcomes.orientation(home, now.date()))):
        try:
            if on and (about := find()):
                lines += ["", *about]
        except Exception as e:  # noqa: BLE001
            lines.append(f"({what} could not be looked at: {e})")

    # resurfacing: memory is partly what one is reminded of
    try:
        rs = index.resurface(now.date()) if parts.on("resurfacing") else []
        if rs:
            lines.append("")
            lines.append("## Resurfacing")
            for r in rs:
                lines.append(resurfacing_line(r))
    except Exception:  # noqa: BLE001
        pass

    # what there is to decide about skills
    if parts.on("skill_mining"):
        try:
            if about := skills.orientation(home, now):
                lines += ["", *about]
        except OSError:
            pass

    # timeline
    if parts.on("timeline"):
        lines.append("")
        lines.append(f"## Last {TIMELINE_DAYS} days (timeline tool for more)")
        try:
            start = (now.date() - timedelta(days=TIMELINE_DAYS)).isoformat()
            lines.append(index.timeline(start, now.date().isoformat()))
        except Exception as e:  # noqa: BLE001
            lines.append(f"(timeline unavailable: {e})")

    # goals, if Agent keeps a board: whole, never cut
    gp = home / "memory" / "goals.md"
    if gp.exists() and parts.on("goals"):
        g = gp.read_text(encoding="utf-8", errors="replace").strip()
        lines.append("")
        lines.append("## Goals (memory/goals.md)")
        lines.append(g)

    if wrong := parts.trouble():
        lines += ["", wrong]

    # body
    if not parts.on("self_report"):
        return "\n".join(lines)
    lines.append("")
    lines.append("## Body")
    st = index.stats()
    if st.get("built"):
        lines.append(f"Memory index built {st.get('built_at', '?')[:16]}: "
                     + ", ".join(f"{k} {v}" for k, v in st.items() if k not in ("built", "built_at", "last_day", "unread"))
                     + f"; last day indexed {st.get('last_day')}." + (f" {left}." if (left := index.left_out(st)) else ""))
    else:
        lines.append("Memory index not built yet: it holds what was remembered since. The night builds it from the files, or scripts/reindex.py now.")
    try:
        from body import usage
        u = usage.summary(home, state, now)
        lines.append(u[0].upper() + u[1:])
    except Exception:  # noqa: BLE001
        pass
    lines.append("Tools: search_memory, recall_day, timeline, remember, send_message, body_status (MCP) plus those of " + engine.cli + ".")
    try:
        lines.extend(version_lines(state))
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(lines)


CHANGES_SHOWN = 10


def new_here(home: Path, state: Path, now: datetime) -> bool:
    """No session has ended yet, and nothing tells of a day before this one."""
    memory = home / "memory"
    return not (state / "sessions.jsonl").exists() and not (memory / "handoff.md").exists() and \
        not any(p.stem < now.date().isoformat() for p in memory.glob("????-??-??.md"))


def last_words(prompt: str) -> str:
    """The prompt of a session's last breath, with the questions what isn't on record yet and what could be easier next time: nobody knows it better than who
    has just done it."""
    return "\n\n".join([prompt, *([ON_RECORD] if parts.on("on_record") else []), *([EASIER_NOW] if parts.on("make_easier") else [])])


def as_chosen(mind: str) -> str:
    """How it is noted which mind was asked for: with its program, since with some of them it is the program that chooses, and then there is no name."""
    return f"{engines.active().name}:{manner.plain(mind)}"


def note_chosen(state: Path, mind: str, came: bool = True) -> None:
    """Which mind was asked for. `came`: whether it did the run; if another stood in for it, it has seen nothing yet of what was shown in this session."""
    from body.state import State
    with State(state) as db:
        was, now_ = db.get("chosen_mind") or "", as_chosen(mind)
        if came:
            db.set("unseen", "")
        elif was and was != now_:
            db.set("unseen", was)
        db.set("chosen_mind", now_)


def changed_from(state: Path, mind: str = "", fresh: bool = False) -> str:
    """The one that was asked for last time, in words; "" when it is the same as now (`mind`, or the one that is chosen), or nobody knows. `fresh`: for a new session,
    in which nothing stands of what the one before was shown while another mind stood in."""
    from body.state import State
    with State(state) as db:
        noted = fresh and db.get("unseen") or db.get("chosen_mind") or ""
    now_, (engine, _, was) = as_chosen(mind or parts.mind()), noted.partition(":")
    if engine not in engines.NAMES:                          # a name alone
        engine, was = engines.active().name, noted
    if not noted or f"{engine}:{manner.plain(was)}" == now_:
        return ""
    return was or f"the one that {engines.find(engine).cli} chose"


def resurfacing_line(r: dict) -> str:
    who = f", {r['origin']}" if r.get("origin") else ""
    return f"- {r['when']} ({r['date']}, {r['source']}/{r['kind']}{who}): {r['text']}"


def version_lines(state: Path) -> list[str]:
    """When the CLI has updated since the last orientation: the versions, and what they added.
    These update themselves, and tools that arrive unannounced are tools that go unused."""
    engine = engines.active()
    exe = paths.get("AGENT_PROGRAM") or engine.program
    ver, path = engine.version(exe) if exe else "", state / "engine_version.json"
    if not ver:
        return []
    try:
        last = json.loads(path.read_text(encoding="utf-8"))
        last = last.get("version") if last.get("engine") == engine.name else None
    except (OSError, ValueError):
        last = None
    if last == ver:
        return []
    path.write_text(json.dumps({"engine": engine.name, "version": ver, "seen_at": datetime.now().isoformat(timespec="minutes")}),
                    encoding="utf-8")
    name = engine.cli[0].upper() + engine.cli[1:]
    if not last:
        return ["", f"{name} here is {ver}. From now on this orientation says when it updates, and what came with it."]
    added, fixes, page = engine.changes(last, ver)
    out = ["", f"## {name} updated since your last session: {last} → {ver}"]
    if added is None:
        return out + ([f"(The changelog could not be fetched: {page})"] if page else [])
    out += [f"- {a}" for a in added[:CHANGES_SHOWN]]
    rest = [f"{len(added) - CHANGES_SHOWN} more additions"] if len(added) > CHANGES_SHOWN else []
    rest += [f"{fixes} fixes"] if fixes else []
    if rest or not added:
        out.append(f"({', '.join(rest) or 'only fixes'}: {page})")
    return out


def _log_entries(path: Path, day: date, as_written: bool = False) -> list[tuple[datetime, str, str]]:
    """(time, speaker, text) for each entry of one daily log; continuation lines join their entry, on one line or `as_written`."""
    out: list[tuple[datetime, str, str]] = []
    gap = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = LOG_ENTRY.match(line)
        if m:
            hh, mm, ss = map(int, m.group(1).split(":"))
            out.append((datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm, second=ss),
                        m.group(2).strip(), m.group(3)))
        elif out and line.strip():
            t, who, text = out[-1]
            out[-1] = (t, who, f"{text}{' ' if not as_written else '\n\n' if gap else '\n'}{line.strip()}")
        gap = not line.strip()
    return out


def since_handoff(home: Path, since: datetime, now: datetime, from_handoff: bool = True) -> list[str]:
    """What the daily log holds between `since` and now: Operator's messages first (their own budget),
    then everything else, newest kept when a budget runs out; compaction marks are only counted."""
    entries = []
    d = since.date()
    while d <= now.date():
        p = home / "memory" / f"{d.isoformat()}.md"
        if p.exists():
            entries += [e for e in _log_entries(p, d) if since < e[0] <= now]
        d += timedelta(days=1)
    compactions = sum(1 for _, who, text in entries if who == "body" and text.startswith("context compacted"))
    entries = [e for e in entries if not (e[1] == "body" and e[2].startswith("context compacted"))]

    def pick(group, entry_cap, total_cap):
        kept, used = [], 0
        for t, who, text in reversed(group):
            if who.startswith("drive "):
                text = "began"
            text = " ".join(text.split())
            if len(text) > entry_cap:
                text = text[:entry_cap] + " …"
            if used + len(text) > total_cap:
                break
            kept.append((t, who, text))
            used += len(text)
        return kept

    operator = [e for e in entries if e[1] == "Operator"]
    kept = pick(operator, SINCE_OPERATOR_ENTRY, SINCE_OPERATOR_CHARS) + pick(
        [e for e in entries if e[1] != "Operator"], SINCE_OTHER_ENTRY, SINCE_OTHER_CHARS)
    kept.sort()
    start = f"the handoff ({since.strftime('%a %H:%M')})" if from_handoff else since.strftime("%a %H:%M")
    head = f"## Since {start}, from the daily log"
    if not entries:
        return [head, "Nothing logged since then."]
    out = [head]
    for t, who, text in kept:
        stamp = t.strftime("%H:%M") if t.date() == now.date() else t.strftime("%a %H:%M")
        out.append(f"- {stamp} {who}: {text}")
    notes = []
    if len(kept) < len(entries):
        notes.append(f"{len(entries) - len(kept)} older or longer entries not shown")
    if compactions:
        notes.append(f"{compactions} compaction{'s' if compactions != 1 else ''}")
    logs = ", ".join(f"memory/{(since.date() + timedelta(days=i)).isoformat()}.md"
                     for i in range((now.date() - since.date()).days + 1))
    out.append(f"({'; '.join(notes) + '. ' if notes else ''}Whole text: {logs}.)")
    return out


def _home_changes(home: Path, since_iso: str | None) -> list[str]:
    """Commits to the self tree since the last session started that Agent did not make."""
    import subprocess
    if not since_iso or not (home / ".git").exists():
        return []
    try:
        p = subprocess.run([*git(home, "log"), f"--since={since_iso}", "--format=%an\x1f%ad %an: %s",
                            "--date=format:%m-%d %H:%M"], capture_output=True, text=True, encoding="utf-8", timeout=15, env=keyless())
    except (OSError, subprocess.SubprocessError):
        return []
    if p.returncode != 0:
        return []
    rows = [l.split("\x1f", 1) for l in p.stdout.splitlines() if "\x1f" in l]
    return [text for author, text in rows if author.strip().lower() != "agent"][:12]


def _runtime_changes(runtime: Path, since_iso: str | None) -> list[str]:
    """Commits to the runtime since the last session started."""
    import subprocess
    if not since_iso:
        return []
    since = since_iso
    try:
        p = subprocess.run([*git(runtime, "log"), f"--since={since}", "--format=%ad %s", "--date=format:%m-%d %H:%M"],
                           capture_output=True, text=True, timeout=15, env=keyless())
        return [l for l in p.stdout.splitlines() if l.strip()][:12] if p.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        return []


def _ago(td: timedelta) -> str:
    s = int(td.total_seconds())
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h"
    return f"{s // 86400} d"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    text = compose()
    print(text)
    print(f"\n--- {len(text)} chars ≈ {len(text) // 4} tokens", file=sys.stderr)
