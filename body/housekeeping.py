"""Clerical work that is not Agent: scripts, and the clerical mind in a throwaway session with a tight brief."""
from __future__ import annotations

import logging
import subprocess
import tempfile
from datetime import date, timedelta
from pathlib import Path

from . import engines, procs
from .config import Config
from .daylog import quoted
from .machine import BASH, QUIET, WINDOWS
from .secrets import KEYS, keyless
from .session import housekeeping as run_model

log = logging.getLogger("body.housekeeping")

SUMMARY_SYSTEM = (
    "You are a clerical process in an agent runtime. "
    "You are not the agent. You read one day's log and write a short factual summary file for Agent's timeline. "
    "Third person, past tense, plain and specific: what happened, what was decided, what was left open, "
    "and anything Operator said that Agent should remember. Under 1,500 characters. No preamble, no headings "
    "other than the title line. Do not editorialise. Write the file and reply only 'done'."
)


SUMMARY_LOOKBACK_DAYS = 14


def daily_summary(cfg: Config, day: date | None = None) -> str:
    """One day's summary if `day` is given; otherwise every finished day in the last
    SUMMARY_LOOKBACK_DAYS that has a log and no summary, so a skipped night is caught up."""
    if day is not None:
        return _summarise_day(cfg, day)
    today = date.today()
    results = []
    for n in range(SUMMARY_LOOKBACK_DAYS, 0, -1):
        d = today - timedelta(days=n)
        result = _summarise_day(cfg, d)
        if not (result.startswith("no log") or result.startswith("summary for")):
            results.append(f"{d}: {result}")
    return "; ".join(results) or "nothing to summarise"


def _summarise_day(cfg: Config, day: date) -> str:
    log_path = cfg.home / "memory" / f"{day.isoformat()}.md"
    sdir = cfg.home / "memory" / "daily-summaries"
    out_path = sdir / f"{day.isoformat()}-summary.md"   # Agent's existing naming convention
    if not log_path.exists():
        return f"no log for {day}"
    if out_path.exists() or (sdir / f"{day.isoformat()}.md").exists():
        return f"summary for {day} exists"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = (f"Read {log_path} (it may be long; read it all). Then write {out_path} with the first line "
              f"'# {day.isoformat()} — summary (generated)' followed by the summary.")
    res = run_model(cfg, prompt, SUMMARY_SYSTEM, allowed_tools="Read,Write", max_turns=24)
    if out_path.exists():
        log.info("daily summary written for %s (%s turns)", day, res.turns)
        return f"written {out_path.name}"
    return f"model finished but no file written: {res.text[:200]}"


def run_script(cfg: Config, script: str, timeout: int = 1800) -> str:
    path = (cfg.runtime / script) if not Path(script).is_absolute() else Path(script)
    if path.suffix.lower() == ".ps1":
        args = ["powershell" if WINDOWS else "pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)]
    elif path.suffix.lower() == ".sh":
        args = [BASH, str(path)]
    elif path.suffix.lower() == ".py":
        args = [cfg.python_bin, str(path)]
    else:
        args = [str(path)]
    code, said, wrong = _ran(args, cfg.runtime, keyless(), timeout)
    out = (said + wrong).strip()
    log.info("script %s exit %s: %s", path.name, code, out[-300:].replace("\n", " | "))
    return f"exit {code}: {out[-500:]}"


def _ran(args: list[str], cwd: Path, env: dict[str, str], limit: int) -> tuple[int, str, str]:
    """(exit code, what it printed, what it said of errors). Both go into files: something that it leaves running would hold a pipe open, and the body
    with it. When its time is up it is ended, with all it has started, and TimeoutExpired says so."""
    with tempfile.TemporaryDirectory(prefix="agent-run-", ignore_cleanup_errors=True) as d:
        files = [Path(d) / n for n in ("out", "err")]
        with files[0].open("wb") as out, files[1].open("wb") as err:
            p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=str(cwd), env=env, **QUIET)
        try:
            code = p.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            procs.end_tree(p.pid)
            raise
        return code, *(f.read_bytes().decode("utf-8", "replace") for f in files)


CHECK_S, CHECK_SAYS = 60, 4000


def check(cfg: Config, name: str, env: dict[str, str]) -> tuple[bool, str]:
    """A check of the agent's own, run before a drive or a wake-up that names it (its "if"): whether to breathe, and what it
    printed. It gets what the agent's commands get in a breath and nothing more. One that is broken must not silence what it
    guards, so then the breath is drawn and says so."""
    from .machine import venv_python
    from .scheduler import check_file
    path, wrong = check_file(name, cfg.home)
    if wrong:
        return True, f"(Your check could not be run: {wrong}.)"
    own = venv_python(cfg.home)
    try:
        code, said, error = _ran([str(own if own.is_file() else cfg.python_bin), str(path)], cfg.home, {k: v for k, v in env.items() if k not in KEYS}, CHECK_S)
    except (OSError, subprocess.SubprocessError) as e:
        return True, f"(Your check {name} is broken: {str(e)[:300]})"
    if code in (0, 1):
        return code == 0, f"Your check {name} printed:\n{quoted(said.strip()[:CHECK_SAYS])}" if said.strip() else ""
    return True, f"(Your check {name} is broken: exit code {code}. {error.strip()[-600:]})"


def nightly_sync(cfg: Config) -> str:
    from .sync import nightly
    return nightly(cfg.home, cfg.runtime, cfg.repos)


def prune_cap_transcripts(cfg: Config) -> str:
    """Delete the empty session transcripts a usage cap leaves behind, where the CLI leaves any (Engine.prune)."""
    return engines.find(cfg.engine)(cfg).prune()


ROLLUP_SYSTEM = (
    "You are a clerical process in an agent runtime. "
    "You are not the agent. You read a set of shorter summaries and write one longer-range summary for Agent's "
    "timeline: the arc of the period, what was made, what was decided, "
    "what stayed open. Third person, past tense, specific, no editorialising. Write the file with "
    "your file tool and reply only 'done'."
)


def weekly_summary(cfg: Config, week_start: date | None = None) -> str:
    """The last completed ISO week (Monday to Sunday) from its daily summaries."""
    today = date.today()
    monday = week_start or (today - timedelta(days=today.weekday() + 7))
    days = [monday + timedelta(days=i) for i in range(7)]
    y, w, _ = monday.isocalendar()
    out_path = cfg.home / "memory" / "weekly-summaries" / f"{y}-W{w:02d}.md"
    if out_path.exists():
        return f"weekly {y}-W{w:02d} exists"
    sdir = cfg.home / "memory" / "daily-summaries"
    inputs = [p for d in days for p in (sdir / f"{d.isoformat()}-summary.md", sdir / f"{d.isoformat()}.md") if p.exists()]
    if len(inputs) < 3:
        return f"weekly {y}-W{w:02d}: only {len(inputs)} daily summaries; skipped"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = (f"Read these daily summaries: {', '.join(str(p) for p in inputs)}. Then write {out_path} with the "
              f"first line '# Week {y}-W{w:02d} ({days[0]} to {days[-1]}) — summary (generated)' followed by "
              f"the summary, 1,500 to 3,000 characters.")
    res = run_model(cfg, prompt, ROLLUP_SYSTEM, allowed_tools="Read,Write", max_turns=30)
    return f"written {out_path.name}" if out_path.exists() else f"no file written: {res.text[:200]}"


def monthly_summary(cfg: Config, month: date | None = None) -> str:
    """The previous calendar month from its weekly summaries (falling back to daily ones)."""
    today = date.today()
    first_this = today.replace(day=1)
    m = month or (first_this - timedelta(days=1)).replace(day=1)
    next_m = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
    out_path = cfg.home / "memory" / "monthly-summaries" / f"{m.strftime('%Y-%m')}.md"
    if out_path.exists():
        return f"monthly {m.strftime('%Y-%m')} exists"
    wdir = cfg.home / "memory" / "weekly-summaries"
    inputs = []
    for p in sorted(wdir.glob("*.md")) if wdir.exists() else []:
        try:
            y, w = p.stem.split("-W")
            monday = date.fromisocalendar(int(y), int(w), 1)
        except ValueError:
            continue
        if m <= monday < next_m or m <= monday + timedelta(days=6) < next_m:
            inputs.append(p)
    if not inputs:
        sdir = cfg.home / "memory" / "daily-summaries"
        inputs = [p for p in sorted(sdir.glob(f"{m.strftime('%Y-%m')}-*.md"))] if sdir.exists() else []
    if not inputs:
        return f"monthly {m.strftime('%Y-%m')}: nothing to summarise"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = (f"Read these summaries: {', '.join(str(p) for p in inputs)}. Then write {out_path} with the first "
              f"line '# {m.strftime('%B %Y')} — summary (generated)' followed by the summary, 2,000 to 4,000 characters.")
    res = run_model(cfg, prompt, ROLLUP_SYSTEM, allowed_tools="Read,Write", max_turns=40)
    return f"written {out_path.name}" if out_path.exists() else f"no file written: {res.text[:200]}"


def proposals_digest(cfg: Config) -> str:
    """One message to Operator listing proposals still waiting. No model involved."""
    from .proposals import digest_text
    from .channels import Channels
    text = digest_text(cfg.home)
    if not text:
        return "nothing waiting on Operator"
    ok, detail = Channels(cfg).send(text)
    return f"digest sent ({detail})" if ok else f"digest NOT sent: {detail}"


MINING_SYSTEM = (
    "You are a clerical process in an agent runtime. "
    "You are not the agent. You read a week of Agent's session records (what was thought and done inside each "
    "breath) and look for ROUTINES: the same sequence of steps or tools toward the same kind of goal, done "
    "three or more times. For each routine you find (at most three), write a draft skill for Agent to accept "
    "or discard: a file <home>/tools/skill-drafts/<slug>/SKILL.md with YAML frontmatter (name, description "
    "beginning 'Use when…') and then the steps in second person, terse, concrete, naming the tools and paths "
    "Agent actually used. Do not invent routines; if nothing repeated, write nothing and reply 'none'. "
    "Never write into the live skills folder (.claude/skills or .agents/skills) directly. Reply with the slugs you wrote, or 'none'."
)


def skill_mining(cfg: Config) -> str:
    """Weekly: draft skills from routines repeated in the week's session records."""
    sdir = cfg.home / "memory" / "sessions"
    week = [sdir / f"{(date.today() - timedelta(days=i)).isoformat()}.md" for i in range(1, 8)]
    inputs = [p for p in week if p.exists()]
    if len(inputs) < 3:
        return f"only {len(inputs)} session records this week; skipped"
    drafts = cfg.home / "tools" / "skill-drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    before = {p.name for p in drafts.iterdir() if p.is_dir()}
    prompt = (f"Read these session records: {', '.join(str(p) for p in inputs)}. The home is {cfg.home}. "
              f"Existing drafts (do not duplicate): {', '.join(sorted(before)) or 'none'}.")
    res = run_model(cfg, prompt, MINING_SYSTEM, allowed_tools="Read,Write,Glob,Grep", max_turns=40, effort="high")
    after = {p.name for p in drafts.iterdir() if p.is_dir()}
    new = sorted(after - before)
    return f"{len(new)} draft(s): {', '.join(new)}" if new else f"no new drafts ({res.text[:80]})"


def backup(cfg: Config) -> str:
    from .backup import nightly
    return nightly()


TASKS = {"backup": backup, "daily_summary": daily_summary, "nightly_sync": nightly_sync, "prune_cap_transcripts": prune_cap_transcripts,
         "weekly_summary": weekly_summary, "monthly_summary": monthly_summary,
         "proposals_digest": proposals_digest, "skill_mining": skill_mining}
