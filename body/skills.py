"""The agent's skills: how a thing is done, worked out once and kept, so that the next time begins where the last one ended.

A skill is a folder with a SKILL.md (the open form, agentskills.io) and, beside it, the scripts that it runs. The CLI shows the
mind each one's name and when it is for; the mind opens the one that it needs. They lie where the engine in use looks for them,
and go along when the engine is changed.

They come about in two ways. The agent keeps one when a piece of work has just shown how it goes (the tool keep_skill; the last
breath of a session asks for it). Or a clerk finds in a month's records what was done again and again and writes a draft
(housekeeping.skill_mining), which the agent takes or leaves. Nothing becomes a skill by itself.

What has been measured of skills that a model writes for itself is sobering, and the rules here follow it. Written before the
work they make it worse, so one has to say when it was done. Most of those that failed had never been opened, so the words that
say when it is for matter more than the steps, and it is counted which are opened. Patches did better than rewriting, so a skill
that exists is edited, never written anew. And some help nobody any more once the model is better: scripts/trial.py --skill runs
its cases with it and without."""
from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import engines, habits, paths

log = logging.getLogger("body.skills")
DRAFTS, ASIDE = Path("tools/skill-drafts"), Path("tools/skills-aside")
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
NAME_MAX, WHEN_MAX = 64, 1024              # the open form's own limits
STEPS_MAX = 20_000                         # some 5,000 tokens, as the form advises; the rest belongs into files beside it
MANY = 40                                  # past this the right one is hard to find in the list, and some CLIs cut the list short
DRAFT_DAYS = 30                            # a draft that nobody took by then is no longer spoken of
UNOPENED_DAYS = 30
COMMON = set("when use used using with that this from into your what have will need needs want wants something someone about after before "
             "operator agent make makes done does the and for are was has had its it's how new one any all".split())


@dataclass
class Skill:
    name: str
    when: str                              # what it is for, in the words in which the need for it comes up
    at: Path                               # its folder
    steps: str = ""
    about: dict = field(default_factory=dict)        # made, done, seen, by: where it comes from

    @property
    def file(self) -> Path:
        return self.at / "SKILL.md"


# ------------------------------------------------------------------ the file
def parsed(text: str) -> tuple[dict, str]:
    """(what its head says, the rest). As much of YAML as such a head needs: a value on the line, quoted or not, one folded over
    the lines below it, and one level of names under `metadata`."""
    m = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)(.*)", text, re.S)
    if not m:
        return {}, text
    head, key = {}, ""
    for ln in m[1].splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        named = re.match(r"(\s*)([\w-]+):\s*(.*)$", ln)
        if named and not named[1]:
            key, value = named[2], named[3].strip()
            head[key] = {} if key == "metadata" else "" if re.fullmatch(r"[>|][+-]?\d?", value) else _plain(value)
        elif key == "metadata":
            if named:
                head[key][named[2]] = _plain(named[3].strip())
        elif key:
            head[key] = f"{head[key]} {ln.strip()}".strip()
    return head, m[2].strip()


def _plain(v: str) -> str:
    if len(v) > 1 and v[0] == v[-1] == '"':
        try:
            return str(json.loads(v))
        except ValueError:
            return v[1:-1]
    return v[1:-1].replace("''", "'") if len(v) > 1 and v[0] == v[-1] == "'" else v


def read(folder: Path) -> Skill | None:
    try:
        head, steps = parsed((folder / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return Skill(folder.name, head.get("description", ""), folder, steps, head.get("metadata", {}))


def written(name: str, when: str, steps: str, about: dict) -> str:
    """A text in double quotes, as JSON writes it, is YAML too."""
    say = lambda v: json.dumps(" ".join(str(v).split()), ensure_ascii=False)          # noqa: E731
    return (f"---\nname: {name}\ndescription: {say(when)}\n" + ("metadata:\n" + "".join(f"  {k}: {say(v)}\n" for k, v in about.items() if v) if about else "")
            + f"---\n\n{steps.strip()}\n")


# ------------------------------------------------------------------ where they are
def folder(home: Path | None = None, engine=None) -> Path:
    return (home or paths.home()) / (engine or engines.active()).skills_dir


def within(place: Path) -> list[Skill]:
    return [s for d in sorted(place.iterdir()) if d.is_dir() and (s := read(d))] if place.is_dir() else []


def live(home: Path | None = None) -> list[Skill]:
    return within(folder(home))


def drafts(home: Path | None = None) -> list[Skill]:
    return within((home or paths.home()) / DRAFTS)


def aside(home: Path | None = None) -> list[Skill]:
    return within((home or paths.home()) / ASIDE)


def gather(home: Path, engine) -> list[str]:
    """Each CLI looks in a folder of its own, so what was learnt under the last one has to come along. One that is here already stays as it is."""
    to, came = folder(home, engine), []
    for other in sorted({engines.find(n).skills_dir for n in engines.NAMES} - {engine.skills_dir}):
        for s in within(home / other):
            if not (to / s.name).exists():
                to.mkdir(parents=True, exist_ok=True)
                shutil.move(s.at, to / s.name)
                came.append(s.name)
    if came:
        log.info("skills brought over to %s: %s", engine.skills_dir, ", ".join(came))
    return came


# ------------------------------------------------------------------ keeping one
class No(ValueError):
    """Why it is not kept, in words for the agent."""


def keep(home: Path, name: str, when: str = "", steps: str = "", done: str = "") -> tuple[Skill, str]:
    """(the skill, what to look at now). A draft of that name is taken with what is given here in the place of what it says."""
    from .secrets import redacted
    name = name.strip().lower()
    if not NAME.fullmatch(name) or len(name) > NAME_MAX:
        raise No(f"{name!r} can't be its name: small letters, digits and single hyphens, such as weekly-report")
    to, draft = folder(home) / name, read(home / DRAFTS / name)
    if to.exists():
        raise No(f"there is a skill of that name already. Change what is wrong in {to / 'SKILL.md'} and leave the rest: a skill rewritten loses what it knew")
    when, steps = " ".join(when.split()) or (draft.when if draft else ""), steps.strip() or (draft.steps if draft else "")
    about = dict(draft.about) if draft else {}
    if done := " ".join(done.split()):
        about["done"] = done
    if not when or not steps:
        raise No("say when it is for and what the steps are" + ("" if draft else f". There is no draft called {name} to take them from"))
    if not (about.get("done") or about.get("seen")):
        raise No("say in `done` when you did this, and how it went. Steps that nobody has gone through yet are a guess, and a guess that is "
                 "written down gets followed: do the work first")
    if len(when) > WHEN_MAX:
        raise No(f"when it is for takes {len(when):,} characters, and {WHEN_MAX:,} are read. Say it in two sentences")
    if len(steps) > STEPS_MAX:
        raise No(f"its steps take {len(steps):,} characters, and it is read whole each time. Keep what is always needed under {STEPS_MAX:,} and put "
                 "the rest into files beside it, each named where it is needed")
    if redacted(steps) != steps or redacted(when) != when:
        raise No("there is a key in it. Say where the key is to be found, and leave it out")
    others, about["made"] = live(home), date.today().isoformat()
    if draft:
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(draft.at, to)          # with the scripts that lie beside it
    to.mkdir(parents=True, exist_ok=True)
    (to / "SKILL.md").write_text(written(name, when, steps, about), encoding="utf-8", newline="\n")
    return read(to), "\n".join(_to_look_at(home, to, when, steps, others))


def _to_look_at(home: Path, to: Path, when: str, steps: str, others: list[Skill]) -> list[str]:
    out = []
    if near := [s for s in others if _alike(when, s.when)]:
        out.append("Near to it: " + "; ".join(f"{s.name} ({s.when[:120]})" for s in near[:3]) + ". If one of them is for the same need, put what is "
                   "new into that one and remove this: of two that are alike, the wrong one gets opened.")
    lost = [p for p in dict.fromkeys(re.findall(r"(?<![\w/\\.:-])((?:[\w.-]+/)+[\w.-]+\.(?:py|sh|ps1|js|mjs|ts|md|json|toml|ya?ml|txt|csv))\b", steps))
            if not any((d / p).exists() for d in (to, home))]
    if lost:
        out.append(f"Named in it and not there: {', '.join(lost[:5])}. Paths in a skill start from its own folder; write the others out whole.")
    if len(others) >= MANY:
        out.append(f"You have {len(others) + 1} skills now. Past {MANY} the right one is hard to find: put aside what you no longer open.")
    return out


def _alike(a: str, b: str) -> bool:
    x, y = ({w for w in re.findall(r"[^\W\d_]{4,}", t.lower())} - COMMON for t in (a, b))
    return bool(x and y) and len(x & y) >= max(2, .5 * min(len(x), len(y)))


# ------------------------------------------------------------------ and putting it away
def put_aside(home: Path, name: str) -> Path | None:
    """Out of the mind's sight, and nothing of it lost."""
    return _moved(folder(home), name, home / ASIDE) or _moved(home / DRAFTS, name, home / ASIDE)


def bring_back(home: Path, name: str) -> Path | None:
    return _moved(home / ASIDE, name, folder(home))


def _moved(place: Path, name: str, to: Path) -> Path | None:
    """Only what is a skill there, by the name that it has there."""
    if name not in {s.name for s in within(place)}:
        return None
    to.mkdir(parents=True, exist_ok=True)
    dest = next(d for n in range(1, 1000) if not (d := to / (name if n == 1 else f"{name}-{n}")).exists())
    shutil.move(place / name, dest)
    return dest


# ------------------------------------------------------------------ how they are doing
def tried(name: str) -> dict | None:
    """The last trial of it (scripts/trial.py --skill), or None."""
    for p in sorted((paths.state() / "trials").glob("*.json"), reverse=True):
        try:
            row = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and row.get("skill") == name:
            return row
    return None


def standing(home: Path, state: Path, now: datetime | None = None) -> list[dict]:
    """Each live skill with how often it was opened in thirty days, when last, and since when it has been there."""
    now = now or datetime.now()
    used, month = habits.uses(home, state, until=now.date()), (now.date() - timedelta(days=UNOPENED_DAYS)).isoformat()
    rows = []
    for s in live(home):
        days = used.get(s.name.lower(), {})
        made = s.about.get("made") or datetime.fromtimestamp(s.file.stat().st_mtime).date().isoformat()
        rows.append({"name": s.name, "when": s.when, "made": made, "from": s.about.get("done") or s.about.get("seen") or "",
                     "opened": sum(n for d, n in days.items() if d >= month), "last": max(days, default=""),
                     "idle": made < month and max(days, default="") < month})
    return rows


def laid_out(home: Path, state: Path) -> dict:
    """All of them for Operator's page: those in use with how they are doing, what a clerk suggests, what lies aside."""
    have = {s.name for s in live(home)}
    return {"live": [{**r, "trial": (tried(r["name"]) or {}).get("report", "")} for r in standing(home, state)],
            "drafts": [{"name": d.name, "when": d.when, "from": d.about.get("seen", ""), "change": d.name in have} for d in drafts(home)],
            "aside": [{"name": a.name, "when": a.when} for a in aside(home)]}


def whole(home: Path, where: str, name: str) -> dict | None:
    """One to read: its file as it is, and what lies beside it."""
    place = {"live": folder(home), "drafts": home / DRAFTS, "aside": home / ASIDE}.get(where)
    s = next((s for s in within(place) if s.name == name), None) if place else None
    return s and {"text": s.file.read_text(encoding="utf-8", errors="replace"),
                  "beside": sorted(p.relative_to(s.at).as_posix() for p in s.at.rglob("*") if p.is_file() and p != s.file)[:50]}


def orientation(home: Path, now: datetime | None = None) -> list[str]:
    """What there is to decide about them, for the opening of a session. Nothing, when there is nothing."""
    now, out = now or datetime.now(), []
    young = (now - timedelta(days=DRAFT_DAYS)).timestamp()
    have = {s.name for s in live(home)}
    if waiting := [d for d in drafts(home) if d.file.stat().st_mtime > young]:
        out += ["## Skill drafts, from what you did again and again",
                f"A clerk wrote them from your records, into {DRAFTS.as_posix()}/. Read one, put right what is wrong in it, and take it with keep_skill(name); "
                f"move one that you don't want to {ASIDE.as_posix()}/, and it isn't proposed again.",
                *(f"- {d.name}{' (a change to the one you have: put what is right of it into yours)' if d.name in have else ''}: {d.when}" for d in waiting)]
    if len(have) > MANY:
        out += [f"You have {len(have)} skills, and past {MANY} the right one is hard to find in the list. Join those that go together, and put aside the rest."]
    return out


def in_a_line(home: Path, state: Path) -> str:
    """For body_status: how many, which are opened, which are not, what waits."""
    rows, n = standing(home, state), len(drafts(home))
    if not rows and not n:
        return ""
    most = sorted((r for r in rows if r["opened"]), key=lambda r: -r["opened"])[:5]
    idle = [r["name"] for r in rows if r["idle"]]
    return (f"skills: {len(rows)} in {folder(home).relative_to(home).as_posix()}/" + (f"; opened most in {UNOPENED_DAYS} days: " + ", ".join(
            f"{r['name']} {r['opened']}x" for r in most) if most else "") + (f"; not opened in that time: {', '.join(idle)}" if idle else "")
            + (f"; {n} draft(s) in {DRAFTS.as_posix()}/" if n else ""))
