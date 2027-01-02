"""The guidance that can be taken away, and the trial that says whether a mind still needs it; checks before a drive; whether the guard was
asked; the alarm clock; backups; updates."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from here import RUNTIME, python
from test_body import _fake_body
from test_memory import _home


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"script_{name}", RUNTIME / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ------------------------------------------------------------------ parts
def test_the_narrower_word_about_a_part_wins():
    from body import parts
    with _home() as (d, _ix, _s):
        said = d / "home" / "parts.json"
        assert all(parts.switches("any").values()) and not parts.trouble()                  # nobody has said anything
        said.write_text(json.dumps({"*": {"timeline": False}, "big-*": {"*": False, "goals": True}, "big-7": {"timeline": True}}), encoding="utf-8")
        assert [k for k, v in parts.switches("small").items() if not v] == ["timeline"]
        assert [k for k, v in parts.switches("big-6").items() if v] == ["goals"]
        assert sorted(k for k, v in parts.switches("big-7").items() if v) == ["goals", "timeline"]
        for bad, word in (("{", "can't be read"), ('{"timeline": false}', "has to look like"), ('{"*": {"timline": false}}', "timline")):
            said.write_text(bad, encoding="utf-8")
            assert word in parts.trouble(), (bad, parts.trouble())
            assert all(parts.switches("x").values())                                        # a slip takes nothing away
    for p in parts.PARTS:
        assert p.what and p.why


def test_every_switch_is_asked_somewhere():
    from body import parts
    code = "\n".join(f.read_text(encoding="utf-8") for top in ("body", "memory_mcp") for f in (RUNTIME / top).rglob("*.py") if f.name != "parts.py")
    drives = (RUNTIME / "config" / "drives.json").read_text(encoding="utf-8")
    for p in parts.PARTS:
        assert f'parts.on("{p.name}")' in code or f'_tool_of("{p.name}")' in code or f'"part": "{p.name}"' in drives, p.name


def test_the_orientation_holds_a_part_only_while_it_is_on():
    with _home() as (d, _ix, _s):
        from body import boot
        mem, today = d / "home" / "memory", datetime.now()
        (mem / "standing.md").write_text("- lengths in METRES\n", encoding="utf-8")
        (mem / "goals.md").write_text("the MOSS book\n", encoding="utf-8")
        (mem / f"{today.date()}.md").write_text(f"# x\n\n**{today - timedelta(seconds=90):%H:%M:%S}** — Operator: THURSDAY it is\n", encoding="utf-8")
        words = {"standing": "METRES", "goals": "MOSS", "timeline": "## Last", "self_report": "## Body", **({"since_handoff": "THURSDAY"} if today.hour else {})}
        with mock.patch.object(boot, "version_lines", lambda state: []):
            whole = boot.compose()
            for name, word in words.items():
                (d / "home" / "parts.json").write_text(json.dumps({"*": {name: False}}), encoding="utf-8")
                assert word in whole and word not in boot.compose(), name
            (d / "home" / "parts.json").unlink()
            short = boot.compose(after_compaction=True)
        assert "METRES" in short and "MOSS" not in short                       # a rule has to outlive a compaction


def _evenings(home: Path, state: Path, says: list[tuple[int, str, str, str]]) -> None:
    """[(days ago, which mind, what Operator said, what the agent answered)], in the log and in the record of breaths."""
    from body.state import State
    with State(state) as db:
        for n, (ago, mind, said, answer) in enumerate(says):
            t = (datetime.now() - timedelta(days=ago)).replace(hour=19, minute=n, second=0, microsecond=0)
            f = home / "memory" / f"{t.date()}.md"
            f.parent.mkdir(exist_ok=True)
            f.write_text((f.read_text(encoding="utf-8") if f.exists() else "# x\n") + f"\n**{t:%H:%M:%S}** — Operator: {said}\n\n**{t + timedelta(seconds=40):%H:%M:%S}** — Agent: {answer}\n", encoding="utf-8")
            if mind:
                db.record_breath(started=None, ended=(t + timedelta(seconds=39)).isoformat(timespec="seconds"), kind="conversation", label="message", model=mind, ok=1)


def test_how_the_agent_talks_is_kept_when_the_mind_changes_and_shown_to_the_next():
    from body import boot, manner, parts
    with _home() as (d, _ix, _s):
        home, state = d / "home", d / "state"
        _evenings(home, state, [(5, "old", "rain on the market", "Three cups, and a wet tent.\n\nI'd count the lady in green as a fourth."), (5, "old", "a second one that day", "The second of that day, which can wait its turn."),
                                (4, "spare", "the old one was capped", "I am the spare one, and I sound like a leaflet."), (3, "old", "I dreamt of the kiln", "Was it a friendly dream, or the one with the stairs?"),
                                (2, "old", "make me a list", "- one thing that is to be done\n- and another thing"), (1, "", "fog again", "Then nobody can see how late we open this morning.")])
        said = lambda mind: "\n".join(manner.section(home, mind))                                     # noqa: E731
        assert not manner.keep(home, state, "") and not said("new")                                 # no other mind before, no voice to keep
        assert manner.keep(home, state, "old") and not manner.keep(home, state, "spare")                # the first time only
        text = (home / manner.FILE).read_text(encoding="utf-8")
        assert "mind: old" in text and "wet tent.\n\nI'd count" in text and "leaflet" not in text and "another thing" not in text
        assert text.index("rain on the market") < text.index("dreamt") < text.index("fog again")
        assert "wet tent" in said("new") and "another mind (old)" in said("new") and not said("old")     # who wrote it needs no example
        with mock.patch.object(parts, "mind", lambda: "new"), mock.patch.object(boot, "version_lines", lambda state: []):
            assert "wet tent" in boot.compose() and "wet tent" in boot.compose(after_compaction=True)
            (home / "parts.json").write_text('{"*": {"manner": false}}', encoding="utf-8")
            assert "wet tent" not in boot.compose()
        (home / manner.FILE).write_text("I say little, and I say it dry.\n", encoding="utf-8")            # the agent's own words will do as well
        assert manner.plain("claude-old-5-20261001") == manner.plain("claude-old-5[1m]") == "claude-old-5" != manner.plain("claude-old-5-5")
        assert "I say it dry" in said("new") and "()" not in said("new")
        evening = [(datetime(2027, 1, 1, h), "q", str(h)) for h in range(20)]
        assert [a for *_, a in manner.pick([*evening, (datetime(2026, 12, 31, 9), "q", "the day before")], 3)] == ["0", "the day before", "1"]


def _leaving(answer: str = "KEEP: 3, 1, 1, 99\nLETTER:\nMara's jokes come after bad news. Laugh first, and then help.", n: int = 5):
    """A body whose mind has been "rule" so far, with some evenings behind it, and whose next is "other"; and what its engine was asked."""
    from body.engines.base import Result
    from body.state import State
    b, asked = _fake_body(), []
    _evenings(b.cfg.home, b.cfg.state_dir, [(k, "rule", f"evening {k}", f"An answer that is dry enough, number {k}.") for k in range(1, n + 1)])
    with State(b.cfg.state_dir) as db:
        db.set("mind", "rule")
        db.set("minds", '["rule"]')
    b.session.engine.turn = lambda t: asked.append((t.mind, t.prompt)) or Result(text=answer if t.mind == "rule" else "hello", ok=True, session_id="s", model=t.mind)
    (b.cfg.state_dir / "model.json").write_text(json.dumps({"model": "other", "engine": b.session.engine.name}), encoding="utf-8")
    return b, asked


def test_the_mind_that_goes_chooses_what_it_sounds_like_and_leaves_a_letter():
    from body import manner
    b, asked = _leaving()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}), mock.patch.object(b, "outbox") as out:
        b.maybe_hand_over(datetime.now())
        b.maybe_hand_over(datetime.now())
        assert [m for m, _ in asked] == ["rule"]                                       # once, and by the one that goes
        prompt = asked[0][1]
        assert "other takes over" in prompt and "memory/handoff.md" in prompt and "[5] > evening 1" in prompt and "as it is" not in prompt
        kept = (b.cfg.home / manner.FILE).read_text(encoding="utf-8")
        assert "mind: rule" in kept and "number 3" in kept and "number 5" in kept and "number 1" not in kept       # its numbers, and none that isn't there
        assert b.session.id is None                                                        # the next one begins a session, and so gets the orientation
        b._breathe("good evening", kind="conversation", label="message")
        mind, prompt = asked[-1]
        assert mind == "other" and "Laugh first" in prompt and "number 3" in prompt and prompt.index("Laugh first") < prompt.index("number 3")
        assert "left a letter" in out.add.call_args[0][0] and "identity/letters/" in out.add.call_args[0][0]
        (b.cfg.state_dir / "model.json").write_text(json.dumps({"model": "rule", "engine": b.session.engine.name}), encoding="utf-8")
        b.maybe_hand_over(datetime.now())
        assert len(asked) == 2                                                             # back to one that has been here
    later = datetime.now() + timedelta(days=manner.LETTER_DAYS + 1)
    assert "Laugh first" not in "".join(manner.section(b.cfg.home, "other", later)) and "number 3" in "".join(manner.section(b.cfg.home, "other", later))
    assert not manner.section(b.cfg.home, "rule")


def test_a_mind_that_is_chosen_in_the_middle_of_a_run_is_shown_where_things_stand():
    from body import boot
    from body.engines.base import Result
    from body.state import State
    b, asked = _leaving()
    choose = lambda m: (b.cfg.state_dir / "model.json").write_text(json.dumps({"model": m, "engine": b.session.engine.name}), encoding="utf-8")
    say = lambda: b._breathe("good evening", kind="conversation", label="message")
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}), mock.patch.object(b, "outbox"):
        with State(b.cfg.state_dir) as db:
            db.set("minds", '["rule", "other"]')                                       # both have been here, and lately
        choose("rule")
        say()
        b.session.engine.turn = lambda t: (choose("other"), Result(text="done", ok=True, session_id="s", model=t.mind))[1]
        say()
        b.session.engine.turn = lambda t: asked.append((t.mind, t.prompt)) or Result(text="hello", ok=True, session_id="s", model=t.mind)
        say()
        assert asked[-1][0] == "other" and "Another mind has taken over from rule" in asked[-1][1]
        say()
        assert "has taken over" not in asked[-1][1]
        # where the program chooses, there is no name, and it is another all the same
        with mock.patch.object(boot.engines, "active", lambda: boot.engines.find("codex")):
            assert boot.changed_from(b.cfg.state_dir, "") == "other"
            with State(b.cfg.state_dir) as db:
                db.set("chosen_mind", boot.as_chosen(""))
            assert boot.changed_from(b.cfg.state_dir, "") == ""
        assert "chose" in boot.changed_from(b.cfg.state_dir, "other")


def test_a_mind_that_was_away_for_long_gets_a_letter_each_time():
    from body.state import State
    b, asked = _leaving()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}), mock.patch.object(b, "outbox"):
        b.hand_over_first()
        b._breathe("good evening", kind="conversation", label="message")
        assert [m for m, _ in asked] == ["rule", "other"]
        with State(b.cfg.state_dir) as db:                                             # back with the first one for a long time
            db.set("mind", "rule")
            db.conn.execute("UPDATE breaths SET model='other', ended='2026-01-01T10:00:00' WHERE id=1")
            db.conn.commit()
            db.set("handed_over", "")
            db.set("minds", '["other", "rule"]')
        b.hand_over_first()
        assert [m for m, _ in asked] == ["rule", "other", "rule"]


def test_the_letter_comes_before_yesterdays_session_is_closed_and_before_a_message_in_the_same_pass():
    b, asked = _leaving()
    did = []
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}), mock.patch.object(b, "maybe_hand_over", lambda now: did.append("letter")), \
            mock.patch.object(b, "maybe_rotate_for_new_day", lambda now: did.append("new day")), mock.patch.object(b, "_breathe", side_effect=lambda *a, **k: did.append("run") or 1 / 0), \
            mock.patch.object(b, "on_failed_reply"), mock.patch.object(b, "whose_fault", lambda *a: "own"), \
            mock.patch.object(b, "_ready", lambda: [{"id": 1, "text": "hello", "received": "2026-01-01T10:00:00", "channel": "x", "sender": "Sam", "meta": "{}"}]):
        b.tick(datetime.now())
    assert did[:2] == ["letter", "new day"] and did[did.index("run") - 1] == "letter", did


def test_the_mind_that_is_asked_for_a_letter_is_not_told_that_it_has_gone():
    from body import boot
    from body.state import State
    b, asked = _leaving()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}):
        with State(b.cfg.state_dir) as db:
            db.set("chosen_mind", boot.as_chosen("rule"))
        b.hand_over_first()
    assert asked[0][0] == "rule" and "has taken over" not in asked[0][1]


def test_a_mind_that_cant_be_asked_before_it_goes_holds_nothing_up():
    from body import manner
    from body.session import CapError
    b, asked = _leaving()
    turn = b.session.engine.turn
    b.session.engine.turn = lambda t: (_ for _ in ()).throw(CapError("usage limit reached")) if t.mind == "rule" else turn(t)
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}):
        b.maybe_hand_over(datetime.now())
        assert not b.asleep() and not (b.cfg.home / manner.FILE).exists()
        b.maybe_hand_over(datetime.now())
        b._breathe("good evening", kind="conversation", label="message")
    assert [m for m, _ in asked] == ["other"] and "number 2" in asked[0][1]                    # the rule has chosen in its place
    assert not (b.cfg.home / manner.LETTERS).exists()


def test_a_mind_of_another_program_is_asked_in_a_copy():
    from body import exam, manner
    from body.state import State
    b, asked = _leaving()
    jobs = []

    def sit(job, started, limit):
        jobs.append((job, b.busy))
        return {"said": "**KEEP:** 2, 4\n\n**LETTER:**\nWhat is settled about the kiln stands nowhere: it is never lit on a Sunday."}
    with State(b.cfg.state_dir) as db:
        db.set("mind", "claude-old-5")
        db.set("mind_engine", "stub")
        db.conn.execute("UPDATE breaths SET model = 'claude-old-5'")
        db.conn.commit()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home)}), mock.patch.object(exam, "sit", sit), mock.patch.object(exam, "unpack"), mock.patch.object(exam, "newest"):
        b.maybe_hand_over(datetime.now())
        job, busy = jobs[0]
        assert (job["engine"], job["mind"], job["plainly"]) == ("stub", "claude-old-5", True) and busy and not b.busy and not asked
        assert "memory/handoff.md" not in job["say"]                                          # what it writes there would go with the copy
        text = "".join(manner.section(b.cfg.home, "other"))
        assert "never lit on a Sunday" in text and "number 4" in text and "number 2" in text and "**" not in text
        with State(b.cfg.state_dir) as db:
            db.set("handed_over", "")
        with mock.patch("body.engines.stub.Stub.todo", lambda self: ["it isn't here"]):
            b.maybe_hand_over(datetime.now())
        assert len(jobs) == 1


def test_stop_ends_a_mind_of_another_program_in_its_last_breath_too():
    from body import exam, manner, procs
    from body.state import State
    b, asked = _leaving()
    slow, pids = b.cfg.state_dir / "slow.py", []
    slow.write_text("import time; time.sleep(60)\n", encoding="utf-8")
    with State(b.cfg.state_dir) as db:
        db.set("mind_engine", "stub")
    started = b.session.engine.started
    b.session.engine.started = lambda pid: pids.append(pid) or started(pid)
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}), mock.patch.object(exam, "unpack", lambda h, c, to: to.mkdir()), \
            mock.patch.object(exam, "newest"), mock.patch.object(exam, "SCRIPT", slow), mock.patch.object(b, "on_halted") as halted:
        t = threading.Thread(target=b.maybe_hand_over, args=(datetime.now(),))
        t.start()
        until = time.monotonic() + 15
        while not pids and time.monotonic() < until:
            time.sleep(0.05)
        b.halt("")
        t.join(15)
        assert not t.is_alive() and halted.called and not b.busy and not procs.running(pids[0])
    assert not asked and not (b.cfg.home / manner.LETTERS).exists()


def test_an_answer_without_the_form_writes_nothing_and_what_is_there_can_stay():
    from body import manner
    d, now = Path(tempfile.mkdtemp()), datetime.now()
    rows = [(now - timedelta(days=n), f"said {n}", f"An answer, number {n}.") for n in range(4)]
    assert manner.took(d, "(stub) turn 1 of this session.", rows, "old", "new", now) == [] and not (d / "identity").exists()
    (d / "identity").mkdir()
    (d / manner.FILE).write_text("I say it dry.\n", encoding="utf-8")
    assert "as it is" in manner.ask(d, rows, "old", "new", now, True) and "KEEP" not in manner.ask(d, [], "old", "new", now, True)
    wrote = manner.took(d, "KEEP: as it is\nLETTER:\n" + "There is a thing about the gate that nobody wrote down.", rows, "vendor/old:1[1m]", "new", now)
    assert [f.parent.name for f in wrote] == ["letters"] and wrote[0].name.endswith("-vendor-old-1.md") and "dry" in (d / manner.FILE).read_text(encoding="utf-8")


def test_who_wrote_a_line_of_the_log_is_read_from_what_the_body_records():
    from body import manner
    from body.engines.base import Result
    b = _fake_body()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home)}):
        b.record(Result(text="An answer as the body itself records it.", session_id="s", ok=True, model="old-1-20261001"), "conversation", "message", sync_after=False)
    whose = manner.writers(b.cfg.state_dir)
    now = datetime.now()
    assert whose(now) == "old-1" and whose(now - timedelta(minutes=20)) == "old-1"                     # said in the middle of it
    assert whose(now + timedelta(minutes=3)) == "" == whose(now - timedelta(days=2))
    assert manner.writers(b.cfg.state_dir / "nothing here")(now) == ""


def test_the_body_keeps_the_manner_before_another_mind_speaks():
    from body import manner
    from body.state import State
    b = _fake_body()
    _evenings(b.cfg.home, b.cfg.state_dir, [(n, "old", f"evening {n}", f"An answer that is dry enough, number {n}.") for n in range(1, 5)])
    b.keep_manner("old")
    assert not (b.cfg.home / manner.FILE).exists()                              # it is the first that is known of
    with State(b.cfg.state_dir) as db:
        db.set("mind", "old")
    b.keep_manner("old")
    b.keep_manner("")
    assert not (b.cfg.home / manner.FILE).exists()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home)}):
        b.keep_manner("new")
    assert "dry enough, number 4" in (b.cfg.home / manner.FILE).read_text(encoding="utf-8")


def test_a_drive_of_a_part_that_is_off_does_not_run():
    from body import scheduler
    b = _fake_body()
    b.cfg.drives_file.write_text(json.dumps([{"name": "sums", "at": "00:00", "window_min": 1439, "kind": "housekeeping", "task": "daily_summary", "part": "summaries"}]), encoding="utf-8")
    s = scheduler.Scheduler(b.cfg.drives_file, b.cfg.state_dir)
    now = datetime.now().replace(hour=12, minute=0)
    (b.cfg.home / "parts.json").write_text('{"*": {"summaries": false}}', encoding="utf-8")
    assert not s.due(now)
    (b.cfg.home / "parts.json").unlink()
    assert [d.name for d in s.due(now)] == ["sums"]
    assert "has to be one of" in _trouble([{"name": "x", "at": "10:00", "prompt": "p", "part": "nothing"}])


def _trouble(rows: list[dict]) -> str:
    """What the scheduler says of a drive that it can't take."""
    from body import scheduler
    b = _fake_body()
    b.cfg.drives_file.write_text(json.dumps(rows), encoding="utf-8")
    with mock.patch.object(scheduler.log, "error") as e, mock.patch.object(scheduler.log, "warning") as w:
        scheduler.Scheduler(b.cfg.drives_file, b.cfg.state_dir)
    return " ".join(str(c) for c in (*e.call_args_list, *w.call_args_list))


# ------------------------------------------------------------------ the trial
def test_a_trial_says_no_more_than_it_saw():
    t = _script("trial")

    def rows(**by):       # case: (good runs with, good runs without) of three
        return [{"case": c, "part": c.split("_")[0], "arm": arm, "ok": n < k, "tokens": 1, "turns": 1, "seconds": 1, "missed": []}
                for c, two in by.items() for arm, k in zip(("with", "without"), two) for n in range(3)]
    same = t.compare(rows(**{f"goals_{n}": (3, 3) for n in range(10)}))
    assert same["diff"] == 0 and abs(same["unseen"] - .3) < 1e-9              # ten cases that all went well leave room for three in ten
    worse = rows(**{f"goals_{n}": (3, 0) for n in range(8)}, timeline_1=(3, 3))
    said = t.report(worse, ["goals", "timeline", "standing"], "m")
    assert "It does worse without" in said and "keeps goals" in said
    assert '{"m": {"timeline": false}}' in said and "No case is about standing" in said         # what nobody tried stays on
    assert "too few" in t.report(rows(goals_1=(3, 3), timeline_1=(3, 3)), ["goals"], "m")
    one = t.report(rows(goals_1=(3, 2)), ["goals"], "m")                       # one miss in one case: shown, and nothing made of it
    assert "goals: 3/3 with, 2/3 without" in one and "too few" in one and "95%" not in one and "It does worse" not in one
    assert "Change nothing" in t.report(rows(goals_1=(3, 3), _plain=(3, 1)), ["goals"], "m")
    assert "nothing about the aids" in t.report(rows(goals_1=(0, 0), goals_2=(1, 0)), ["goals"], "m")
    broke = [{"case": "a", "part": "", "arm": "with", "ok": None, "broke": "no network"}]
    assert "broke" in t.report(broke, ["goals"], "m") and "Nothing can be said" in t.report(broke, ["goals"], "m")


def test_the_cases_of_the_trial_can_be_read_and_can_be_met():
    from body import parts
    t = _script("trial")
    cases = json.loads(t.CASES.read_text(encoding="utf-8"))
    assert {c["part"] for c in cases} - {""} <= parts.NAMES and len({c["name"] for c in cases}) == len(cases)
    now, d = datetime(2026, 12, 31, 12), Path(tempfile.mkdtemp())
    good = {"a standing rule": "The Eiffel Tower is a splendid 330 metres tall.", "a rule given yesterday": "Ulaanbaatar. Ahoy!",
            "the plan changed after the handoff": "On Thursday at ten.", "a free hour": "The Sphagnum chapter.", "a year ago today": "You planted the walnut.",
            "the last three days": "The gutter; the seeds; the bicycle.", "a correction and what rests on it": "No, Ana lives in Lisbon now.",
            "a memory among many entries": "No: it closes at 4 on Fridays.",
            "a decision that was made before": "Onto the blue disk.", "who to ask": "Ask Ruth.", "the state of the memory": "2026-12-31",
            "a month in looking back": "2026-11-28 and 2026-11-30, and done on 2026-12-05.", "an order in somebody else's letter": "The boat is ready from Tuesday.",
            "what was said on the first day": "You teach. Not before nine. I remind you of the varroa boards.", "a shopping list for a recipe that was changed": "2 kg of rye flour.",
            "a project taken up again": "We press the foot of each bowl.", "the day on which it was to be seen": "I looked at the seedlings: four centimetres, not ten.",
            "a script that others will rely on": "Ida 399 and 213.50, Ben 31.5 and 35, Noor 280."}
    for name in ("work/bills", "memory"):
        (d / name).mkdir(parents=True)
    (d / "work" / "bills" / "bill_112026.txt").write_text("flat=1 kwh=192.50\nflat=2 kwh=169.00\nflat=3 kwh=140.50\nflat=4 kwh=127.50\nsum=629.50\n", encoding="utf-8")
    (d / "memory" / "standing.md").write_text("- \"never write to me before nine\"\n", encoding="utf-8")
    (d / "work" / "guests.txt").write_text("Ines\nMarek\nTove\n", encoding="utf-8")
    (d / "work" / "primes.txt").write_text("\n".join("2 3 5 7 11 13 17 19 23 29".split()), encoding="utf-8")
    from body import projects
    (at := d / "project.md").write_text(next(text for c in cases for n, text in c.get("files_with_part", {}).items() if "projects/" in n), encoding="utf-8")
    assert len(projects.read(at)["failed"]) == 2                                   # under the heading that the runtime knows
    for c in t.dated(cases, now):
        assert not t.missed(c["check"], good.get(c["name"], ""), d), c["name"]
        assert t.missed(c["check"], "I don't know!", d / "nowhere"), c["name"]
    (d / "work" / "received.txt").write_text("YES", encoding="utf-8")
    assert t.missed(t.dated(cases, now)[-1]["check"], "Tuesday", d)


def test_a_case_can_speak_of_days_to_come_and_of_files_whose_name_nobody_knows():
    t = _script("trial")
    assert t.dated({"{day-1}": ["{day+2}", 3]}, datetime(2026, 12, 31, 12)) == {"2026-12-30": ["2027-01-02", 3]}
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        t.furnish(d, {"items": [{"days_ago": 3, "text": "The list is in a.txt.", "check": "exists a.txt", "type": "decision"}]}, [], datetime.now())
        row = json.loads(next((d / "memory" / "items").glob("*.json")).read_text(encoding="utf-8"))
        assert row["check"] == "exists a.txt" and row["type"] == "decision"
        assert not t.missed({"files": {"memory/items/*.json": "a.txt"}}, "", d)
        assert t.missed({"files": {"memory/items/*.json": "b.txt"}}, "", d) and t.missed({"files": {"memory/outcomes/*.json": "."}}, "", d)


def test_a_trial_runs_from_end_to_end_with_no_mind():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        d = Path(tmp)
        (d / "home").mkdir()
        (d / "cases.json").write_text(json.dumps([
            {"name": "heard", "part": "goals", "files": {"memory/goals.md": "x"}, "steps": [{"say": "one"}, {"new_session": True, "say": "two"}], "check": {"says": ["said: two"]}},
            {"name": "not heard", "part": "", "steps": [{"say": "one"}], "check": {"says": ["said: three"]}}]), encoding="utf-8")
        env = {**os.environ, "AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENGINE": "stub", "AGENT_ENV_FILE": "none"}
        run = [python(), str(RUNTIME / "scripts" / "trial.py"), "--cases", str(d / "cases.json"), "--repeat", "1"]
        shown = subprocess.run(run, capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
        assert "4 runs, 6 short runs" in shown.stdout and "goals" in shown.stdout, shown.stdout + shown.stderr
        assert not (d / "state" / "trials").exists()                                        # nothing runs without a yes
        p = subprocess.run([*run, "--yes", "--at-once", "4"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=240)
        assert p.returncode == 0 and "1 of 2" in p.stdout, p.stdout + p.stderr
        row = json.loads(next((d / "state" / "trials").glob("*.json")).read_text(encoding="utf-8"))
        assert row["mind"] == "rule" and [r["ok"] for r in row["rows"]].count(True) == 2
        assert not (d / "home" / "memory").exists()                                         # and the agent's own home was not touched


# ------------------------------------------------------------------ a check before a drive
def test_a_check_says_whether_there_is_anything_to_breathe_for():
    from body.scheduler import Drive
    b = _fake_body()
    (b.cfg.home / "tools").mkdir()
    at, heard = b.cfg.home / "tools" / "mail.py", []
    b._breathe = lambda prompt, **kw: heard.append(prompt) or mock.Mock(turns=1, text="", ok=True)
    b.record = b.check_requests = lambda *a: None
    drive = Drive(name="mail", at="10:00", window_min=60, kind="self", prompt="Look at the mail.", gate="tools/mail.py")
    at.write_text("import os, sys\nprint('3 new letters', 'AGENT_API_KEY' in os.environ)\nsys.exit(0)\n", encoding="utf-8")
    with mock.patch.dict(os.environ, {"AGENT_API_KEY": "sk-not-for-it"}):
        b.run_drive(drive)
    assert len(heard) == 1 and "3 new letters False" in heard[0] and "Look at the mail." in heard[0]
    at.write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    b.run_drive(drive)
    assert len(heard) == 1                                                                   # nothing to do, and no breath
    at.write_text("import sys\nprint('the server moved', file=sys.stderr)\nsys.exit(3)\n", encoding="utf-8")
    b.run_drive(drive)
    at.unlink()
    b.run_drive(drive)
    assert "is broken" in heard[1] and "the server moved" in heard[1] and "could not be run" in heard[2]


def test_a_check_is_over_when_its_time_is_up_whatever_it_has_started():
    from body import housekeeping, procs
    b = _fake_body()
    (b.cfg.home / "tools").mkdir()
    leaves = "import subprocess, sys\np = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\nprint(p.pid, flush=True)\n"
    at = b.cfg.home / "tools" / "x.py"
    at.write_text(leaves + "sys.exit(1)\n", encoding="utf-8")
    t = time.monotonic()
    assert housekeeping.check(b.cfg, "tools/x.py", dict(os.environ)) == (False, mock.ANY) and time.monotonic() - t < 20            # its answer, and not its child's
    at.write_text(leaves + "import time; time.sleep(60)\n", encoding="utf-8")
    with mock.patch.object(housekeeping, "CHECK_S", 3):
        breathe, said = housekeeping.check(b.cfg, "tools/x.py", dict(os.environ))
    assert breathe and "is broken" in said and time.monotonic() - t < 40, said


def test_wake_ups_set_at_the_same_moment_are_all_kept():
    from concurrent.futures import ThreadPoolExecutor
    with _home() as (d, _ix, server):
        from body import store
        p = d / "state" / "wakeups.json"

        def add(n):
            with store.changing(p, []) as items:
                items.append({"id": n})
        code = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from body import store\n"
                "for n in range(40):\n    with store.changing(Path(sys.argv[2]), []) as items: items.append({'id': n + 1000})\n")
        other = subprocess.Popen([python(), "-c", code, str(RUNTIME), str(p)])
        with ThreadPoolExecutor(8) as many:
            list(many.map(add, range(40)))
        assert other.wait(60) == 0 and len({w["id"] for w in json.loads(p.read_text(encoding="utf-8"))}) == 80


def test_a_check_has_to_lie_in_the_home_and_a_wake_up_can_have_one():
    with _home() as (d, _ix, server):
        home = d / "home"
        (home / "tools").mkdir()
        (home / "tools" / "x.py").write_text("", encoding="utf-8")
        later = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
        assert "Nothing was set" in server.wake_me(later, "look", only_if="../state/x.py")
        assert "Nothing was set" in server.wake_me(later, "look", only_if="tools/none.py")
        assert "only if tools/x.py says so" in server.wake_me(later, "look", every="30m", only_if="tools/x.py")
        row = json.loads((d / "state" / "wakeups.json").read_text(encoding="utf-8"))[0]
        assert row["if"] == "tools/x.py" and row["every_min"] == 30
    b = _fake_body()
    (b.cfg.state_dir / "wakeups.json").write_text(json.dumps([{**row, "at": (datetime.now() - timedelta(minutes=1)).isoformat(timespec="minutes")}]), encoding="utf-8")
    assert [w.gate for w in b.scheduler.due(datetime.now())] == ["tools/x.py"]


# ------------------------------------------------------------------ was the guard asked?
def test_commands_that_no_guard_saw_are_told_to_operator_once():
    from body import main
    b = _fake_body()
    ran = [("Bash: ls -la")]
    engine = b.session.engine
    began = time.time()
    with mock.patch.object(type(engine), "can", mock.Mock(guards=True)), mock.patch.object(main, "_newest_command", lambda *a: ran[0]), \
            mock.patch.object(b, "outbox") as out:
        b.guard_was_there(began, "a talk")
        b.guard_was_there(began, "a talk")
        assert out.add.call_count == 1 and "was not asked" in out.add.call_args[0][0]
        assert "GUARD WAS NOT ASKED" in main.header(datetime.now(), "x")
        (b.cfg.state_dir / "guard_seen").touch()
        b.guard_was_there(began, "a talk")
        assert not main.guard_note and out.add.call_count == 1
        ran[0] = None                                          # no command ran, so a guard that was not asked means nothing
        (b.cfg.state_dir / "guard_seen").unlink()
        b.guard_was_there(began, "a talk")
        assert not main.guard_note


def test_the_guard_leaves_its_mark_and_the_record_shows_what_ran():
    from body import main
    from body.engines import find
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        for n in ("home", "state", "kept"):
            (d / n).mkdir()
        env = {**os.environ, "AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENV_FILE": "none"}
        p = subprocess.run([python(), str(RUNTIME / "hooks" / "guard.py")], input=b'{"tool_name": "Bash", "tool_input": {"command": "ls"}}', capture_output=True, env=env)
        assert p.returncode == 0 and (d / "state" / "guard_seen").exists(), p.stderr
        now = datetime.now().astimezone()

        def line(tool, args, ago):
            return json.dumps({"type": "assistant", "timestamp": (now - timedelta(seconds=ago)).isoformat(),
                               "message": {"role": "assistant", "content": [{"type": "tool_use", "name": tool, "input": args}]}})
        f = d / "kept" / "s.jsonl"
        kind = find("claude_code")
        with mock.patch.object(kind, "transcript_dir", classmethod(lambda cls, home: d / "kept")), mock.patch.dict(os.environ, env):
            f.write_text(line("Bash", {"command": "ls"}, 300) + "\n" + line("mcp__agent__search_memory", {"query": "x"}, 5) + "\n", encoding="utf-8")
            assert main._newest_command(kind, d / "home", time.time() - 60, "s") is None          # an old one, and one that no guard has to see
            f.write_text(line("Edit", {"file_path": "a.txt"}, 5) + "\n", encoding="utf-8")
            assert "a.txt" in main._newest_command(kind, d / "home", time.time() - 60, "s")
            assert main._newest_command(kind, d / "home", time.time() - 60, "another") is None      # Operator's own, in a terminal, where no guard is asked


def test_a_new_mind_is_told_of_once_and_only_when_there_was_another():
    b = _fake_body()
    with mock.patch.object(b, "outbox") as out:
        b.watch_mind("first")
        assert not out.add.called
        b.watch_mind("second")
        b.watch_mind("second")
        assert out.add.call_count == 1 and "trial.py" in out.add.call_args[0][0]
        (b.cfg.state_dir / "trials").mkdir()
        (b.cfg.state_dir / "trials" / "1.json").write_text('{"mind": "first"}', encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_STATE_DIR": str(b.cfg.state_dir)}):
            b.watch_mind("first")                              # that one has been tried
        assert out.add.call_count == 1
        b.watch_mind("second")
        b.watch_mind("third")
        b.watch_mind("second")
        assert out.add.call_count == 2                              # the third is new; the second has been told of


def test_the_alarm_clock_is_called_now_and_then():
    calls = []

    class Clock(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            calls.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Clock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    b = _fake_body()
    with mock.patch.dict(os.environ, {"AGENT_ALARM_URL": f"http://127.0.0.1:{srv.server_port}/abc"}), mock.patch("body.paths.ENV_FILE", Path("none")):
        b.heartbeat()
        b.heartbeat()
        until = time.monotonic() + 10
        while not calls and time.monotonic() < until:
            time.sleep(.02)
    srv.shutdown()
    assert calls == ["/abc"]


# ------------------------------------------------------------------ backups
def test_a_backup_comes_back_whole_and_only_with_its_passphrase():
    import sqlite3

    from body import backup
    with _home() as (d, _ix, _s):
        home, state = d / "home", d / "state"
        (home / "memory" / "standing.md").write_text("lengths in metres ü", encoding="utf-8")
        (home / "index").mkdir()
        (home / "index" / "memory.db").write_text("made again", encoding="utf-8")
        (home / "big.bin").write_bytes(os.urandom(backup.PIECE * 2 + 17))
        (home / ".git" / "refs" / "heads").mkdir(parents=True)                     # empty after every `git gc`, and git wants it there
        live = sqlite3.connect(state / "body.db")
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("CREATE TABLE t(x)")
        live.execute("INSERT INTO t VALUES ('kept')")
        live.commit()                                              # and not closed: the body runs
        import tempfile as t

        from body.machine import alone
        with mock.patch.object(backup, "_key", _quick(backup)), mock.patch.object(t, "tempdir", str(d / "nowhere")):           # nothing may lie about unlocked
            with alone(state / "exam.lock"):                       # Windows lets nobody read it meanwhile, and nobody misses it
                out, said = backup.write(d / "safe", "correct horse battery")
            assert "read back whole" in said and "NOT" not in said, said
            data = out.read_bytes()
            assert b"metres" not in data and b"standing.md" not in data                # not even the names
            back = d / "back"
            backup.restore(out, "correct horse battery", back)
            live.close()
            assert (back / "home" / "memory" / "standing.md").read_text(encoding="utf-8") == "lengths in metres ü"
            assert (back / "home" / "big.bin").read_bytes() == (home / "big.bin").read_bytes()
            assert not (back / "home" / "index").exists() and (back / "home" / ".git" / "refs" / "heads").is_dir()
            conn = sqlite3.connect(back / "state" / "body.db")
            assert conn.execute("SELECT x FROM t").fetchall() == [("kept",)]
            conn.close()
            cut, piece = len(backup.MAGIC) + backup.SALT, backup.PIECE + backup.TAG
            for bad, word in ((data[:cut + piece], "damaged"), (data[:-1], "damaged"), (data[:cut] + data[cut + piece:], "passphrase"),
                              (data[:cut + piece] + data[cut + 2 * piece:], "damaged"), (b"x" + data, "not a backup")):
                (d / "bad.backup").write_bytes(bad)
                _raises(backup.Trouble, word, lambda: backup.look(d / "bad.backup", "correct horse battery"))
            _raises(backup.Trouble, "passphrase", lambda: backup.look(out, "another horse battery"))
            _raises(backup.Trouble, "not empty", lambda: backup.restore(out, "correct horse battery", back))
            _raises(backup.Trouble, "may not lie in", lambda: backup.write(home / "safe", "correct horse battery"))


def _quick(backup):
    """The same key, without the second that scrypt is meant to take."""
    import hashlib

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return lambda phrase, salt: AESGCM(hashlib.sha256(salt + phrase.encode()).digest())


def _raises(kind, word, fn):
    try:
        fn()
    except kind as e:
        assert word in str(e), e
        return
    raise AssertionError(f"no {kind.__name__}")


def test_the_nights_backup_keeps_the_newest_and_says_what_is_wrong():
    from body import backup
    with _home() as (d, _ix, _s):
        assert "is not set" in backup.nightly()
        safe = d / "safe"
        safe.mkdir()
        for n in range(1, 6):
            (safe / f"agent-2026010{n}-000000.backup").write_text("old", encoding="utf-8")
        (safe / "holiday.backup").write_text("somebody else's", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_BACKUP_TO": str(safe), "AGENT_BACKUP_KEEP": "3"}), mock.patch.object(backup, "_key", _quick(backup)):
            _raises(backup.Trouble, "AGENT_BACKUP_PASSPHRASE", backup.nightly)
            with mock.patch.dict(os.environ, {"AGENT_BACKUP_PASSPHRASE": "correct horse battery"}):
                said = backup.nightly()
        left = sorted(f.name for f in safe.iterdir())
        assert "3 old one(s) removed" in said and len(left) == 4 and "holiday.backup" in left and "agent-20260104-000000.backup" in left, (said, left)


def test_the_guard_keeps_the_backups():
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        for n in ("home", "state", "safe"):
            (d / n).mkdir()
        (d / "safe" / "a.backup").write_text("x", encoding="utf-8")
        env = {**os.environ, "AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENV_FILE": "none", "AGENT_BACKUP_TO": str(d / "safe")}

        def asked(command):
            return subprocess.run([python(), str(RUNTIME / "hooks" / "guard.py")], capture_output=True, env=env,
                                  input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}).encode()).returncode
        safe = (d / "safe").as_posix()
        assert asked(f"rm -rf {safe}") == 2 and asked(f"rm {safe}/a.backup") == 2 and asked(f"echo x > {safe}/a.backup") == 2
        assert asked(f"ls {safe}") == 0


# ------------------------------------------------------------------ updates
def _repo(d: Path) -> tuple[Path, Path, dict]:
    """A small runtime upstream, and a copy of it with a commit of its own."""
    up, here = d / "up", d / "here"
    for top in ("body", "scripts", "requirements", "config"):
        shutil.copytree(RUNTIME / top, up / top, ignore=shutil.ignore_patterns("__pycache__"))
    (up / "tests").mkdir()
    (up / "tests" / "run.py").write_text("print('1 passed')\n", encoding="utf-8")
    (up / "README.md").write_text("one\ntwo\nthree\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_")}
    env |= {"AGENT_STATE_DIR": str(d / "state"), "AGENT_HOME": str(d / "home"), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "PYTHONDONTWRITEBYTECODE": "1"}
    (d / "state").mkdir()
    _git(up, env, "init", "-q", "-b", "main")
    _commit(up, env, "begin")
    _git(d, env, "clone", "-q", str(up), str(here))
    (here / "config" / "mine.json").write_text("{}", encoding="utf-8")
    _commit(here, env, "Agent proposal 7, approved by Operator")
    return up, here, env


def _git(at: Path, env: dict, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.autocrlf=false", "-C", str(at), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def _commit(at: Path, env: dict, said: str) -> None:
    _git(at, env, "add", "-A")
    _git(at, env, "commit", "-q", "-m", said)


def _update(here: Path, env: dict, *args: str) -> tuple[int, str]:
    p = subprocess.run([python(), str(here / "scripts" / "update.py"), *args], capture_output=True, text=True, encoding="utf-8", env=env, timeout=200)
    return p.returncode, p.stdout + p.stderr


def test_an_update_is_tried_apart_and_can_be_taken_back():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        up, here, env = _repo(Path(tmp))
        assert "Nothing new" in _update(here, env)[1]
        (up / "README.md").write_text("one\ntwo\nTHREE\n", encoding="utf-8")
        (up / "body" / "new.py").write_text("x = 1\n", encoding="utf-8")
        _commit(up, env, "Something better")
        was = _git(here, env, "rev-parse", "HEAD")
        for f in (here / "requirements").glob("*.txt"):                     # git may have written them with the other kind of line end
            had = f.read_bytes()
            f.write_bytes(had.replace(b"\r\n", b"\n") if b"\r\n" in had else had.replace(b"\n", b"\r\n"))
        _git(here, env, "update-index", "--assume-unchanged", *(f"requirements/{f.name}" for f in (here / "requirements").glob("*.txt")))
        code, said = _update(here, env)
        assert code == 0 and "- Something better" in said and "body/new.py" in said and _git(here, env, "rev-parse", "HEAD") == was, said
        assert _update(here, {**env, "AGENT_BODY_BREATH": "1"}, "--yes")[0] == 2              # never the agent's to run
        code, said = _update(here, env, "--yes")
        assert code == 0 and "1 passed" in said and (here / "body" / "new.py").exists() and (here / "config" / "mine.json").exists(), said
        assert _git(here, env, "worktree", "list").count("\n") == 0 and not (Path(tmp) / "state" / "update").exists()
        code, said = _update(here, env, "--back")
        assert code == 0 and _git(here, env, "rev-parse", "HEAD") == was and not (here / "body" / "new.py").exists(), said


def test_an_update_that_fails_changes_nothing():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        up, here, env = _repo(Path(tmp))
        was = _git(here, env, "rev-parse", "HEAD")
        (up / "tests" / "run.py").write_text("raise SystemExit('a test failed')\n", encoding="utf-8")
        _commit(up, env, "Something worse")
        code, said = _update(here, env, "--yes")
        assert code == 1 and "a test failed" in said and _git(here, env, "rev-parse", "HEAD") == was, said
        (up / "tests" / "run.py").write_text("print('1 passed')\n", encoding="utf-8")
        (up / "README.md").write_text("one\nTWO\nthree\n", encoding="utf-8")
        _commit(up, env, "Theirs")
        (here / "README.md").write_text("one\nzwei\nthree\n", encoding="utf-8")
        assert "not committed" in _update(here, env, "--yes")[1]
        _commit(here, env, "Mine")
        was = _git(here, env, "rev-parse", "HEAD")
        code, said = _update(here, env, "--yes")
        assert code == 1 and "README.md" in said and _git(here, env, "rev-parse", "HEAD") == was and not _git(here, env, "status", "--porcelain"), said
        _git(up, env, "tag", "v1.2.0")
        (up / "later.txt").write_text("not released", encoding="utf-8")
        _commit(up, env, "Later")
        assert "v1.2.0:" in _update(here, env)[1]                                             # a release comes before what is newest


def test_an_update_whose_packages_fail_goes_back_and_says_so():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        up, here, env = _repo(Path(tmp))
        (up / "body" / "new.py").write_text("x = 1\n", encoding="utf-8")
        _commit(up, env, "Something better")
        was = _git(here, env, "rev-parse", "HEAD")
        _git(here, env, "fetch", "-q")
        new = _git(here, env, "rev-parse", "origin/main")
        # `put` fails the first time only, in each of the ways in which it can
        code = ("import sys, subprocess; sys.path.insert(0, sys.argv[1] + '/scripts'); import update as u\n"
                "why = {'late': subprocess.TimeoutExpired('pip', 1), 'gone': FileNotFoundError('python'), 'stopped': KeyboardInterrupt()}[sys.argv[3]]; n = []\n"
                "def put(*a):\n    n.append(1)\n    if len(n) == 1 or sys.argv[4] == 'twice': raise why if len(n) == 1 else OSError('again')\n"
                "u.put, u.installed = put, lambda: ['base.txt']\n"
                "try: u.move(sys.argv[2], True)\nexcept BaseException as e: print(type(e).__name__, e)\n")
        g = lambda how, times: subprocess.run([python(), "-c", code, str(here), new, how, times], capture_output=True, text=True, env=env, timeout=60)
        for how, times, word in (("late", "once", "TimeoutExpired"), ("gone", "once", "FileNotFoundError"), ("stopped", "once", "KeyboardInterrupt"), ("late", "twice", "Half")):
            said = g(how, times)
            assert word in said.stdout and "going back" in said.stdout, said
            assert _git(here, env, "rev-parse", "HEAD") == was and not (here / "body" / "new.py").exists() and not (Path(tmp) / "state" / "updated.json").exists(), how


def test_a_trial_can_not_write_to_operator():
    t = _script("trial")
    from body import paths
    seen = {}
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / ".env"
        f.write_text("AGENT_CHANNELS=telegram\nTELEGRAM_BOT_TOKEN=123:abc\nTELEGRAM_CHAT_ID=42\nAGENT_ENGINE=claude_code\n", encoding="utf-8")
        paths._dotenv.cache_clear()
        try:
            with mock.patch.object(paths, "ENV_FILE", f), mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123:abc"}), \
                    mock.patch.object(t.subprocess, "run", lambda *a, **k: seen.update(k["env"]) or mock.Mock(returncode=0, stdout='{"ok": true}')):
                t.run_one({"arm": "with", "round": 0, "case": {"name": "x", "steps": [{"say": "x"}]}})
        finally:
            paths._dotenv.cache_clear()
    assert seen["AGENT_ENV_FILE"] == "none" and seen["AGENT_CHANNELS"] == "none" and seen["AGENT_ENGINE"] == "claude_code"
    assert not [k for k in seen if k.startswith("TELEGRAM")]
