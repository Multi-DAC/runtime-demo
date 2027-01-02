"""Habits that become skills: what was done is put in brief, a clerk drafts from it, the agent keeps, and it is seen what is used."""
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import here  # noqa: E402, F401
from body import habits, skills  # noqa: E402

RUNTIME = Path(__file__).resolve().parent.parent
TOKEN = "123456789:" + "A" * 35


@contextmanager
def _home(engine: str = "claude_code"):
    d = Path(tempfile.mkdtemp()).resolve()
    for p in ("home/memory/sessions", "state"):
        (d / p).mkdir(parents=True)
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENGINE": engine, "AGENT_ENV_FILE": "none"}):
        yield d / "home", d / "state"


def _lived(home: Path, day: date, *breaths: tuple) -> None:
    """(time, who, what it was for, the calls in it), written as the body and sessions.py write them."""
    log, rec = [f"# {day}\n"], [f"# Session record {day}\n"]
    for at, who, what, calls in breaths:
        log.append(f"**{at}:00** — {who}: {what}\n")
        for n, call in enumerate(calls):
            rec.append(f"**{at}:{n + 1:02d}** — {'tool (failed): ' + call[1:] if call.startswith('!') else 'tool: ' + call}\n")
    (home / "memory" / f"{day}.md").write_text("\n".join(log), encoding="utf-8")
    (home / "memory" / "sessions" / f"{day}.md").write_text("\n".join(rec), encoding="utf-8")


REPORT = ["Bash: cd work/report && python fetch.py --week 50", "!Exit code 1 … KeyError: 'week'", "Bash: python work/report/fetch.py --iso-week 2026-50",
          "Write: C:\\agent\\work\\report\\week-50.md", "mcp__agent__send_file: {\"path\": \"week-50.md\"}"]


# ------------------------------------------------------------------ what was done, in brief
def test_a_breath_becomes_one_line():
    with _home() as (home, state):
        day = date(2026, 12, 7)
        _lived(home, day, ("08:10", "Operator", "what's the weather", ["WebSearch: weather"]),
               ("09:00", "drive wake 120000", "the weekly report for the harbour", ["Skill: {\"skill\": \"harbour-words\"}", *REPORT]))
        (b,) = habits.month(home, until=day)                       # an answer with one look is no work
        assert (b.at, b.calls, b.failed, b.skills) == (datetime(2026, 12, 7, 9, 0, 1), 5, 1, ["harbour-words"]), b
        line = str(b)
        assert line.startswith("2026-12-07 09:00 [drive wake 120000: the weekly report for the harbour] 5 calls, 1 failed, opened harbour-words: "), line
        assert "python fetch.py" in line and "writes report/week-50.md" in line and "send_file" in line and "cd" not in line.split(": ")[-1], line


def test_a_month_is_cut_at_its_beginning_and_says_so():
    with _home() as (home, state):
        for n in range(5):
            _lived(home, date(2026, 12, 1 + n), ("09:00", "Operator", f"day {n}", REPORT))
        rows = habits.month(home, until=date(2026, 12, 5))
        assert len(rows) == 5 and habits.in_words(rows).count("\n") == 4
        short = habits.in_words(rows, most=2 * len(str(rows[0])) + 10)
        assert short.startswith("(3 earlier ones are left out)") and "day 4" in short and "day 2" not in short, short
        assert [b.at.day for b in habits.month(home, until=date(2026, 12, 5), days=2)] == [4, 5]


def test_an_occasion_has_to_be_in_the_records():
    with _home() as (home, state):
        for d in (1, 8):
            _lived(home, date(2026, 12, d), ("09:00", "Operator", "the report", REPORT))
        rows = habits.month(home, until=date(2026, 12, 9))
        assert len(habits.borne_out(rows, ["2026-12-01 09:00", " 2026-12-08 09:05", "2026-12-08 09:01", "2026-12-03 09:00", "last week", ""])) == 2


def test_an_opened_skill_is_seen_whatever_the_cli_calls_it():
    for line, name in (('Skill: {"skill": "weekly-report", "args": ""}', "weekly-report"), ("skill: weekly-report", "weekly-report"), ('Skill: {"skill": "plug:weekly-report"}', "weekly-report"),
                       ("Read: /home/a/.agents/skills/weekly-report/SKILL.md", "weekly-report"), (r"run_command: type C:\a\.agents\skills\weekly-report\SKILL.md", "weekly-report"),
                       ("Bash: python .claude/skills/weekly-report/fetch.py", "weekly-report"), ("Edit: /home/a/.claude/skills/weekly-report/SKILL.md", ""), ("Bash: ls .claude/skills", ""),
                       ("Read: /home/a/notes/skills.md", "")):
        assert habits.opened(line) == name, line


def test_uses_are_counted_once_and_again_when_the_record_changes():
    with _home() as (home, state):
        day = date(2026, 12, 7)
        _lived(home, day, ("09:00", "Operator", "x", ['Skill: {"skill": "a"}', 'Skill: {"skill": "a"}', 'Skill: {"skill": "b"}']))
        assert habits.uses(home, state, until=day) == {"a": {"2026-12-07": 2}, "b": {"2026-12-07": 1}}
        with mock.patch.object(habits, "_entries", side_effect=AssertionError("read twice")):
            assert habits.uses(home, state, until=day)["a"] == {"2026-12-07": 2}
        _lived(home, day, ("09:00", "Operator", "x", ['Skill: {"skill": "b"}', "Bash: a much longer line than it was before, so that the file has another size"]))
        assert habits.uses(home, state, until=day) == {"b": {"2026-12-07": 1}}


def test_what_failed_is_in_the_record():
    from body.engines import find
    d = Path(tempfile.mkdtemp())
    say = lambda kind, **b: json.dumps({"type": kind, "timestamp": "2026-12-07T09:00:00Z", "message": {"content": [b]}})         # noqa: E731
    (d / "t.jsonl").write_text("\n".join([say("assistant", type="tool_use", name="Bash", input={"command": "python fetch.py"}),
                                          say("user", type="tool_result", is_error=True, content="Exit code 1\nTraceback\n" + "x" * 400 + "\nKeyError: 'week'"),
                                          say("user", type="tool_result", is_error=True, content=[{"type": "text", "text": "no such file"}]),
                                          say("user", type="tool_result", content="fine"), say("user", type="text", text="a message")]), encoding="utf-8")
    said = [(who, text) for _, who, text in find("claude_code").read_transcript(d / "t.jsonl")]
    assert [w for w, _ in said] == ["tool", "tool (failed)", "tool (failed)"], said
    assert said[1][1].startswith("Exit code 1 Traceback") and said[1][1].endswith("KeyError: 'week'") and len(said[1][1]) < 260 and said[2][1] == "no such file"


def test_the_guard_writes_the_calls_down_where_no_record_can_be_read():
    import subprocess
    from memory_mcp import sessions
    for engine, kept in (("codex", 1), ("claude_code", 0)):
        with _home(engine) as (home, state):
            call = {"hook_event_name": "PreToolUse", "tool_name": "shell", "tool_input": {"command": "python fetch.py"}, "cwd": str(home), "session_id": "s"}
            bad = {**call, "tool_input": {"command": "shutdown -h now"}}
            for what in (call, bad):
                subprocess.run([sys.executable, str(RUNTIME / "hooks" / "guard.py")], input=json.dumps(what), text=True, capture_output=True,
                               env={**os.environ, "AGENT_BODY_BREATH": "1", "AGENT_RUNTIME": str(RUNTIME)}, timeout=60)
            noted = habits.noted(state, date.today())
            assert [t for _, _, t in noted] == ["shell: python fetch.py"] * kept, (engine, noted)
            if kept:
                with mock.patch.object(sessions, "HOME", home):
                    assert "tool: shell: python fetch.py" in sessions.digest_day(date.today(), home).read_text(encoding="utf-8")


# ------------------------------------------------------------------ the file
def test_the_head_of_a_skill_is_read_as_people_write_it():
    for head, when in (("description: Use when: the report is due", "Use when: the report is due"), ('description: "It says \\"now\\": go"', 'It says "now": go'),
                       ("description: 'It''s due'", "It's due"), ("description: >-\n  first line\n  when: second line", "first line when: second line"),
                       ("description: first line\n  goes on", "first line goes on")):
        got, body = skills.parsed(f"---\nname: a\n{head}\nmetadata:\n  seen: \"2026-12-01 09:00, 2026-12-08 09:00\"\n  made: 2026-12-09\nlicense: x\n---\n\n# Steps\n\n---\nend")
        assert got["description"] == when and got["metadata"] == {"seen": "2026-12-01 09:00, 2026-12-08 09:00", "made": "2026-12-09"} and got["license"] == "x", got
        assert body == "# Steps\n\n---\nend"
    assert skills.parsed("no head at all") == ({}, "no head at all")


def test_what_is_written_can_be_read_by_any_yaml():
    when = 'The harbour\'s "weekly" report: when it is due — or late #1'
    text = skills.written("weekly-report", when, "1. Go", {"done": "12-07: two tries", "made": "2026-12-09"})
    assert skills.parsed(text)[0]["description"] == when
    try:
        import yaml
    except ImportError:
        return
    assert yaml.safe_load(text.split("---")[1])["description"] == when


# ------------------------------------------------------------------ keeping one
def _no(home, *a, **k) -> str:
    try:
        skills.keep(home, *a, **k)
    except skills.No as e:
        return str(e)
    raise AssertionError("it was kept")


def test_a_skill_is_kept_from_work_that_was_done():
    with _home() as (home, state):
        when = "Writes the harbour's weekly report. Open it when the report is due or somebody asks for the harbour figures."
        kept, look = skills.keep(home, "weekly-report", when, "1. Run fetch.py", done="today, at the third try")
        assert kept.file == home / ".claude" / "skills" / "weekly-report" / "SKILL.md" and kept.when == when and kept.steps == "1. Run fetch.py"
        assert kept.about == {"done": "today, at the third try", "made": date.today().isoformat()} and look == ""
        assert "a guess" in _no(home, "other", when, "1. Go")                                       # nobody has done it
        assert "already" in _no(home, "weekly-report", when, "1. Go", done="today")                  # never written anew
        assert "say when it is for" in _no(home, "other", "", "1. Go", done="today")
        assert "can't be its name" in _no(home, "../other", when, "1. Go", done="today")
        assert "whole each time" in _no(home, "other", when, "x" * 30_000, done="today")
        assert "two sentences" in _no(home, "other", "x " * 800, "1. Go", done="today")
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": TOKEN}):
            assert "a key" in _no(home, "other", when, f"curl x/bot{TOKEN}/", done="today")
        assert [s.name for s in skills.live(home)] == ["weekly-report"]


def test_what_to_look_at_is_said():
    with _home() as (home, state):
        (home / "tools").mkdir()
        (home / "tools" / "there.py").write_text("")
        skills.keep(home, "weekly-report", "Writes the weekly report about the harbour when it is due.", "1. Go", done="today")
        _, look = skills.keep(home, "harbour-report", "The report on the harbour that is written weekly.", "Run tools/there.py, then tools/gone.py and https://x.org/a/b.md", done="today")
        assert "Near to it: weekly-report" in look and "tools/gone.py" in look and "there.py" not in look and "b.md" not in look, look
        _, look = skills.keep(home, "water-the-plants", "Waters the plants on the sill in the evening.", "1. Go", done="today")
        assert look == ""


def test_a_draft_is_taken_by_its_name_with_what_lies_beside_it():
    with _home("codex") as (home, state):
        d = home / skills.DRAFTS / "weekly-report"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(skills.written("weekly-report", "When the report is due.", "1. Run fetch.py", {"seen": "2026-12-01 09:00"}), encoding="utf-8")
        (d / "fetch.py").write_text("print(1)")
        (said,) = [ln for ln in skills.orientation(home) if ln.startswith("- ")]
        assert said == "- weekly-report: When the report is due."
        kept, _ = skills.keep(home, "weekly-report", when="When the harbour report is due.")
        assert kept.at == home / ".agents" / "skills" / "weekly-report" and (kept.at / "fetch.py").is_file() and kept.steps == "1. Run fetch.py"
        assert kept.when == "When the harbour report is due." and kept.about["seen"] and not d.exists() and skills.orientation(home) == []


def test_an_old_draft_is_no_longer_spoken_of():
    with _home() as (home, state):
        d = home / skills.DRAFTS / "a"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(skills.written("a", "x", "y", {}), encoding="utf-8")
        assert skills.orientation(home) and not skills.orientation(home, datetime.now() + timedelta(days=40))


def test_put_aside_and_brought_back():
    with _home() as (home, state):
        skills.keep(home, "a", "When a thing is due.", "1. Go", done="today")
        assert skills.put_aside(home, "a") == home / skills.ASIDE / "a" and skills.live(home) == [] and [s.name for s in skills.aside(home)] == ["a"]
        skills.keep(home, "a", "When a thing is due again.", "1. Go on", done="today")
        assert skills.put_aside(home, "a").name == "a-2"                                         # the first is not written over
        assert skills.bring_back(home, "a").parent == skills.folder(home) and skills.live(home)[0].when == "When a thing is due."
        for strange in ("..", "../memory", "", "no-such"):
            assert skills.put_aside(home, strange) is None and skills.bring_back(home, strange) is None


def test_skills_come_along_when_the_engine_changes():
    from body.config import load
    from body.session import Session
    with _home() as (home, state):
        skills.keep(home, "a", "When a thing is due.", "1. Go", done="today")
        skills.keep(home, "b", "Another thing.", "1. Go", done="today")
        (home / ".agents" / "skills" / "b").mkdir(parents=True)
        (home / ".agents" / "skills" / "b" / "SKILL.md").write_text("the one that was here", encoding="utf-8")
        (state / "session.json").write_text(json.dumps({"id": "x", "engine": "claude_code", "breaths": 1}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_ENGINE": "codex"}):
            Session(load())
            assert [s.name for s in skills.live(home)] == ["a", "b"]
            assert (home / ".agents" / "skills" / "b" / "SKILL.md").read_text(encoding="utf-8") == "the one that was here"
        assert [s.name for s in skills.live(home)] == ["b"]                                      # the other b still lies where it lay


def test_it_is_seen_which_are_opened():
    with _home() as (home, state):
        today = datetime(2026, 12, 20, 12)
        for name, made in (("often", "2026-10-01"), ("never", "2026-10-01"), ("new", "2026-12-19")):
            d = skills.folder(home) / name
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(skills.written(name, f"For {name}.", "1. Go", {"made": made, "done": "once"}), encoding="utf-8")
        _lived(home, date(2026, 12, 7), ("09:00", "Operator", "x", ['Skill: {"skill": "often"}']))
        _lived(home, date(2026, 11, 2), ("09:00", "Operator", "x", ['Skill: {"skill": "often"}', 'Skill: {"skill": "never"}']))
        rows = {r["name"]: r for r in skills.standing(home, state, today)}
        assert (rows["often"]["opened"], rows["often"]["last"], rows["often"]["idle"]) == (1, "2026-12-07", False)
        assert (rows["never"]["opened"], rows["never"]["last"], rows["never"]["idle"]) == (0, "2026-11-02", True)
        assert not rows["new"]["idle"]                                                           # it has had no chance yet


# ------------------------------------------------------------------ the clerk
def _mine(home, state, *drafts):
    """The clerk, played by a function that writes these drafts: (name, the times in `seen`)."""
    from body import housekeeping
    from body.config import load
    from body.engines.base import Result
    asked = []

    def clerk(cfg, prompt, system, **more):
        asked.append((prompt, system, (state / "housekeeping" / "month.txt").read_text(encoding="utf-8")))
        for name, seen in drafts:
            d = home / skills.DRAFTS / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "SKILL.md").write_text(skills.written(name, f"For {name}.", "1. Go", {"seen": seen}), encoding="utf-8")
        return Result(text="none", ok=True, session_id="", model="m")
    with mock.patch.object(housekeeping, "run_model", clerk):
        return housekeeping.skill_mining(load()), asked


def test_a_draft_that_the_records_dont_bear_out_is_thrown_away():
    with _home() as (home, state):
        days = [date.today() - timedelta(days=n) for n in (3, 10, 17)]
        for d in days:
            _lived(home, d, ("09:00", "Operator", "the weekly report", REPORT))
        skills.keep(home, "old-one", "When something old is due.", "1. Go", done="once")
        skills.keep(home, "unwanted", "When nothing is due.", "1. Go", done="once")
        skills.put_aside(home, "unwanted")
        true, made_up = ", ".join(f"{d} 09:00" for d in days), f"{days[0]} 09:00, {days[0]} 15:00, 2026-01-01 09:00"
        said, ((prompt, system, month),) = _mine(home, state, ("weekly-report", true), ("made-up", made_up), ("old-one", f"{days[1]} 09:00"))
        assert said == "2 draft(s): old-one, weekly-report; thrown away: made-up (1 of its times are in the records)", said
        assert [d.name for d in skills.drafts(home)] == ["old-one", "weekly-report"]
        assert month.count("the weekly report") == 3 and "1 failed" in month
        assert "- old-one: When something old is due." in prompt and "Lying aside:\n- unwanted" in prompt and "Drafted already:\n- none" in prompt, prompt
        assert any("old-one (a change to the one you have" in ln for ln in skills.orientation(home))
        again, _ = _mine(home, state)                       # what was drafted before is not judged again
        assert again == "no new drafts (none)" and len(skills.drafts(home)) == 2


def test_an_idle_month_asks_no_clerk():
    with _home() as (home, state):
        assert _mine(home, state) == ("only 0 breath(s) with work in them this month; skipped", [])


# ------------------------------------------------------------------ what the agent is told
def test_the_question_what_could_be_easier_has_a_switch():
    from body import boot
    with _home() as (home, state):
        assert boot.EASIER in boot.compose() and boot.last_words("Hand off.") == f"Hand off.\n\n{boot.ON_RECORD}\n\n{boot.EASIER_NOW}"
        (home / "parts.json").write_text('{"*": {"make_easier": false, "on_record": false}}', encoding="utf-8")
        assert boot.EASIER not in boot.compose() and boot.last_words("Hand off.") == "Hand off."


def test_the_trial_of_a_skill_says_what_it_is_worth():
    sys.path.insert(0, str(RUNTIME / "scripts"))
    import trial

    def rows(w, wo, turns=(4, 4)):
        return [{"ok": k < n, "arm": arm, "case": "c", "last": {"turns": t, "tokens": 100, "seconds": 5}} for arm, n, t in (("with", w, turns[0]), ("without", wo, turns[1])) for k in range(6)]
    for r, word in ((rows(6, 2), "The skill helps."), (rows(6, 6), "doesn't need it"), (rows(6, 6, (4, 12)), "clearly fewer steps"), (rows(2, 5), "did worse"),
                    (rows(1, 1), "mostly not done either way"), (rows(5, 4), "No clear difference")):
        assert word in trial.report_skill(r, "x"), (word, trial.report_skill(r, "x"))
    assert "Nothing can be said: no mind" in trial.report_skill([{"ok": None, "broke": "no mind"}], "x")


def test_a_run_with_a_skill_has_it_and_not_its_answers():
    sys.path.insert(0, str(RUNTIME / "scripts"))
    import trial
    with _home() as (home, state):
        kept, _ = skills.keep(home, "weekly-report", "When the report is due.", "1. Go", done="today")
        (kept.at / "trial.json").write_text("[]", encoding="utf-8")
        with _home("codex") as (there, _):
            trial.furnish(there, {"name": "c", "steps": []}, [], datetime.now(), str(kept.at))
            assert [s.name for s in skills.live(there)] == ["weekly-report"] and not (skills.folder(there) / "weekly-report" / "trial.json").exists()
