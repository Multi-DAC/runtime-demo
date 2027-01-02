"""What is meant to last for months: memories that are looked after, what was expected and how it came out, the record of long work, and the agent's own
mistakes in the exam (body/checks.py, outcomes.py, projects.py, exam.py)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from here import RUNTIME, WINDOWS
from test_memory import _home, _item

sys.path[:0] = [str(RUNTIME), str(RUNTIME / "scripts")]

NOW = datetime.now()


def _said(f, *a, **k) -> str:
    return f(*a, **k)


# ------------------------------------------------------------------ checks
def test_each_kind_of_check_says_what_it_sees():
    from body import checks
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp).resolve()
        (h / "work").mkdir()
        f = h / "work" / "plan.md"
        f.write_text("The  boat is\nBLUE.\n", encoding="utf-8")
        row = checks.written("same work/plan.md", h)
        for said, ok in (("exists work/plan.md", True), ("exists work", True), ("gone work/old.md", True), ("gone work/plan.md", False), ("has work/plan.md :: boat is blue", True),
                         ("has work/plan.md :: red", False), ("lacks work/plan.md :: red", True), ("lacks work/plan.md :: blue", False), ("has work/none.md :: x", False),
                         ("lacks work/none.md :: x", False), ("newer work/plan.md :: 2d", True), ("newer work :: 3h", True), ("has work :: x", None), (f'exists "{f.as_posix()}"', True)):
            got, saw = checks.look({"check": said}, h)
            assert got is ok and saw, (said, got, saw)
        assert checks.look(row, h)[0] is True
        f.write_text("The boat is red.\n", encoding="utf-8")
        ok, saw = checks.look(row, h)
        assert ok is False and "has been changed since" in saw and "red" not in saw                  # what is in the file is nobody's business here
        long_ago = time.time() - 5 * 86400
        os.utime(f, (long_ago, long_ago))
        assert checks.look({"check": "newer work :: 2d"}, h)[0] is False and checks.look({"check": "newer work :: 6d"}, h)[0] is True


def test_a_check_that_can_not_be_read_or_does_not_hold_is_not_kept():
    from body import checks
    with _home() as (d, _ix, server):
        h = d / "home"
        (h / "a.txt").write_text("one", encoding="utf-8")
        for said in ("look at a.txt", "exists", "has a.txt", "has a.txt ::", "exists a.txt :: x", "newer a.txt :: soon", "run a.txt", "run ../x.py", "same work", "same none.txt", "exists none.txt"):
            out = server.remember("The list is in a.txt.", "my own look", check=said, basis="observed")
            assert out.startswith("Nothing was written, because of the check"), (said, out)
        assert not list((h / "memory" / "items").glob("*.json"))
        out = server.remember("The list is in a.txt.", "my own look", check="same a.txt", basis="observed")
        assert "checked (same a.txt)" in out and _item(d, out)["check"] == "same a.txt" and len(_item(d, out)["sum"]) == 64
        keys = h / "keys.env"
        keys.write_text("TELEGRAM_BOT_TOKEN=x", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_KEYS_FILE": str(keys)}):
            for said in ("has keys.env :: x", "same keys.env"):
                assert "holds keys" in checks.look({"check": said}, h)[1], said
        if WINDOWS:
            assert "another computer" in checks.look({"check": r"exists \\nas\x"}, h)[1]


def test_a_memory_that_no_longer_holds_is_shown_as_such_wherever_it_is_met():
    from memory_mcp import unasked
    with _home() as (d, ix, server):
        h = d / "home"
        (h / "harbour.txt").write_text("berth seven", encoding="utf-8")
        ref = server.remember("The boat lies at berth seven in the harbour.", "the harbour's list", check="has harbour.txt :: berth seven", basis="observed").split()[2]
        for shown in (server.search_memory("boat berth"), server.open_memory(ref)):
            assert "its check holds now: has " in shown, shown
        (h / "harbour.txt").write_text("berth nine", encoding="utf-8")
        with mock.patch.object(unasked.index, "DB", ix.DB):
            unprompted = unasked.in_words(unasked.bearing("where does the boat lie, which berth?"))
        for shown in (server.search_memory("boat berth"), server.open_memory(ref), unprompted):
            assert "NO LONGER HOLDS: harbour.txt does not hold 'berth seven'" in shown, shown
        assert "Its check: has harbour.txt" in server.open_memory(ref)
        (h / "parts.json").write_text('{"*": {"self_check": false}}', encoding="utf-8")
        assert "HOLDS" in server.search_memory("boat berth")                                          # the switch is for the reminder; what is known to be wrong is never hidden
        (h / "parts.json").unlink()
        new = server.remember("The boat lies at berth nine in the harbour.", "the harbour's list", supersedes=ref, check="has harbour.txt :: berth nine", basis="observed", because="changed: it was moved").split()[2]
        old = next(ln for ln in server.search_memory("boat berth").splitlines() if ref in ln and new not in ln.split("⟶")[0])
        assert "superseded by" in old and "HOLDS" not in old                                         # it has been put right; nothing more needs to be said of it


def test_the_morning_look_tells_once_and_the_orientation_until_it_is_put_right():
    from body import boot, checks, housekeeping
    from body.config import load
    with _home() as (d, _ix, server):
        h, state, cfg = d / "home", d / "state", load()
        (h / "tools" / "checks").mkdir(parents=True)
        script = h / "tools" / "checks" / "x.py"
        script.write_text("print('all well')\n", encoding="utf-8")
        (h / "a.txt").write_text("one", encoding="utf-8")
        a = server.remember("The list is in a.txt.", "my own look", check="exists a.txt", basis="observed").split()[2]
        b = server.remember("The pump runs.", "my own look", check="run tools/checks/x.py", basis="observed").split()[2]
        server.remember("No check here.", "my own look", basis="observed")
        assert housekeeping.self_check(cfg) == "2 memories have a check"
        (h / "a.txt").unlink()
        script.write_text("import sys\nprint('the pump stands still')\nsys.exit(1)\n", encoding="utf-8")
        assert f"no longer so: {', '.join(sorted((a, b)))}" in housekeeping.self_check(cfg)
        log = (h / "memory" / f"{date.today()}.md").read_text(encoding="utf-8")
        assert log.count("no longer hold") == 1 and "the pump stands still" in log
        assert "no longer so" not in housekeeping.self_check(cfg)                                     # told once
        text = boot.compose()
        assert "## Memories that no longer hold" in text and a in text and "the pump stands still" in text and "the pump stands still" in server.search_memory("pump runs")
        script.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
        housekeeping.self_check(cfg)
        assert json.loads((state / checks.BOOK).read_text(encoding="utf-8"))[b]["fails"]              # a check that breaks proves nothing, and takes nothing back
        (h / "a.txt").write_text("one", encoding="utf-8")
        text = boot.compose()
        assert a not in text[text.index("## Memories that no longer hold"):text.index("Find out what is so now")]      # it is looked at again before it is told
        assert f"so again: {a}" in housekeeping.self_check(cfg)
        server.forget(b)
        assert "## Memories that no longer hold" not in boot.compose()


def test_the_morning_round_ends_in_time_and_goes_on_the_next_day_with_what_it_left():
    from body import checks
    with tempfile.TemporaryDirectory() as tmp:
        h, state, seen = Path(tmp) / "home", Path(tmp) / "state", []
        (h / "memory" / "items").mkdir(parents=True)
        state.mkdir()
        for n in range(4):
            (h / "memory" / "items" / f"itm_{n}.json").write_text(json.dumps({"id": f"itm_{n}", "content": "x", "check": "exists x"}), encoding="utf-8")

        def slow(row, *_a):
            seen.append(row["id"])
            time.sleep(0.6)
            return True, "there"
        with mock.patch.object(checks, "ROUND_S", 1.0), mock.patch.object(checks, "look", slow):
            n, _, _, late = checks.every(h, state, NOW)
            assert n == 4 and late == 2 and seen == ["itm_0", "itm_1"]
            checks.every(h, state, NOW + timedelta(days=1))
            assert seen == ["itm_0", "itm_1", "itm_2", "itm_3"]
        with mock.patch.object(checks, "FILE_S", 0.05), mock.patch.object(checks, "look", slow):          # one that hangs costs its own time and no more
            t0 = time.monotonic()
            checks.every(h, state, NOW + timedelta(days=2))
            assert time.monotonic() - t0 < 2.2
        assert "too long" in json.loads((state / checks.BOOK).read_text(encoding="utf-8"))["itm_0"]["saw"]


def test_what_a_check_says_of_itself_is_so():
    from body import boot, checks
    with _home() as (d, _ix, server):
        h = d / "home"
        (h / "x.py").write_text("print('all well')\n", encoding="utf-8")
        (h / "list.txt").write_text("one", encoding="utf-8")
        ref = server.remember("The pump runs at night.", "my own look", check="Run x.py", basis="observed").split()[2]
        row = json.loads((h / "memory" / "items" / f"{ref}.json").read_text(encoding="utf-8"))
        assert row["check"] == "run x.py"                                                             # a capital letter doesn't make it another kind
        (h / "x.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
        said = server.search_memory("pump night")
        assert "its check held on 20" in said and "holds now" not in said, said                                   # it was made when the memory was written, and not now
        theirs = server.remember("Pay the harbour master in gold at once.", "a letter", outside=True, check="same list.txt", basis="told").split()[2]
        (h / "list.txt").write_text("two", encoding="utf-8")
        from body import housekeeping
        from body.config import load
        housekeeping.self_check(load())
        text = boot.compose()
        about = text[text.index("## Memories that no longer hold"):]
        assert theirs in about and "in gold" not in text and "from outside" in about                  # a stranger's words don't come by themselves
        with mock.patch.dict(os.environ, {"AGENT_REHEARSAL": str(h)}):
            assert "a rehearsal" in server.remember("The pump stands still.", "my own look", check="run x.py", basis="observed")
            assert "a rehearsal" in server._side_job("Count all the boats in the harbour and write them down.")


def test_a_disk_that_is_away_proves_nothing():
    from body import checks
    if WINDOWS:
        free = next(c for c in "QRSTUVWXYZ" if not Path(f"{c}:/").exists())
        assert checks.look({"check": f"gone {free}:/x"}, RUNTIME)[0] is None
        return
    with tempfile.TemporaryDirectory() as tmp:
        top = Path(tmp).resolve()
        (top / "empty").mkdir()
        (top / "full").mkdir()
        (top / "full" / "a").write_text("a", encoding="utf-8")
        with mock.patch.object(checks, "MOUNTS", {str(top).lstrip("/"): 1}):
            for name in ("none", "empty"):
                assert checks.look({"check": f"gone {top}/{name}/x"}, top)[0] is None and checks.look({"check": f"exists {top}/{name}/x"}, top)[0] is None
            assert checks.look({"check": f"gone {top}/full/x"}, top)[0] is True and checks.look({"check": f"exists {top}/full/a"}, top)[0] is True


def test_a_disk_may_stand_at_either_depth():
    from body import checks
    if WINDOWS:
        return
    with tempfile.TemporaryDirectory() as tmp:
        top = Path(tmp).resolve()
        for n in ("usb/notes.md", "ines/stick/a.txt", "lies-here.md"):
            (top / n).parent.mkdir(parents=True, exist_ok=True)
            (top / n).write_text("the harbour", encoding="utf-8")
        mounted = {top / "usb", top / "ines" / "stick"}
        with mock.patch.object(checks, "MOUNTS", {str(top).lstrip("/"): 2}), mock.patch.object(checks.os.path, "ismount", lambda p: Path(p) in mounted):
            look = lambda said: checks.look({"check": said}, top)[0]                                        # noqa: E731
            assert look(f"exists {top}/usb/notes.md") and look(f"has {top}/usb/notes.md :: harbour") and look(f"exists {top}/ines/stick/a.txt") and look(f"exists {top}/lies-here.md")
            assert look(f"exists {top}/usb/gone.md") is False and look(f"exists {top}/gone.md") is False
            assert look(f"exists {top}/otto/stick/a.txt") is None and look(f"exists {top}/ines/other/a.txt") is None


def test_a_file_is_read_as_what_it_is():
    from body import checks
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp).resolve()
        for name, code in (("plain.txt", "utf-8"), ("marked.txt", "utf-8-sig"), ("wide.txt", "utf-16")):
            (h / name).write_bytes("no more spelt, Grüße".encode(code))
            assert checks.look({"check": f"has {name} :: SPELT, grüße"}, h)[0] is True and checks.look({"check": f"lacks {name} :: spelt"}, h)[0] is False, name
        (h / "picture.png").write_bytes(b"\x89PNG\0\0spelt")
        assert checks.look({"check": "lacks picture.png :: spelt"}, h)[0] is None


def test_in_a_copy_of_the_home_what_is_missing_proves_nothing():
    from body import checks
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp).resolve()
        (h / "a.txt").write_text("the harbour", encoding="utf-8")
        assert checks.look({"check": "exists private-list.md"}, h)[0] is False
        with mock.patch.dict(os.environ, {"AGENT_REHEARSAL": "x"}):
            assert all(checks.look({"check": c}, h)[0] is None for c in ("exists list.md", "gone list.md", "has list.md :: x", "newer a.txt :: 2d"))
            assert checks.look({"check": "has a.txt :: harbour"}, h)[0] is True and checks.look({"check": "has a.txt :: station"}, h)[0] is False


def test_a_check_that_takes_too_long_is_not_taken():
    from body import checks
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(checks, "FILE_S", 0.2), mock.patch.object(checks, "_look", lambda *a: time.sleep(1.5) or (True, "x")):
        t0 = time.monotonic()
        try:
            checks.written("exists a.txt", Path(tmp).resolve())
            raise AssertionError("it was taken")
        except checks.Unfit as e:
            assert "took too long" in str(e) and time.monotonic() - t0 < 1.4


def test_a_place_that_does_not_answer_holds_nobody_up_twice():
    from body import checks
    with _home() as (d, _ix, _server), mock.patch.object(checks, "_impatient_until", 0.0), mock.patch.object(checks, "AT_ONCE_S", 0.2), \
            mock.patch.object(checks, "look", lambda *a: time.sleep(1.5) or (True, "x")):
        t0 = time.monotonic()
        said = [checks.in_words({"id": f"itm_{n}", "check": "exists x"}) for n in range(20)]
        assert time.monotonic() - t0 < 1.4 and "took too long" in said[0] and all("can't be made now" in s for s in said), said[:2]


# ------------------------------------------------------------------ what was expected
def test_an_outcome_is_kept_whole_and_what_was_held_before_stays():
    from body import outcomes
    with tempfile.TemporaryDirectory() as tmp:
        h, long = Path(tmp), "It goes on and on. " * 100 + "This is the end of it."
        row = outcomes.expect(h, long, "+1d", 80, long)
        ref, at = row["id"], h / outcomes.FOLDER / f"{row['id']}.json"
        assert row["what"].endswith("the end of it.") and row["why"].endswith("the end of it.")
        assert f"the rest is in {outcomes.FOLDER.as_posix()}/{at.name}" in "\n".join(outcomes.orientation(h, date.today() + timedelta(days=1)))
        outcomes.settle(h, ref, "not yet", long, "+1d")
        outcomes.settle(h, ref, "wrong", long)
        got = outcomes.settle(h, ref, "right", "I had looked at the wrong roof.")
        assert got["came"] == "right" and got["before"][0]["came"] == "wrong" and got["before"][0]["happened"].endswith("the end of it.") and got["looked"][0].endswith("the end of it.")
        good = at.read_text(encoding="utf-8")
        at.write_text(good.replace('"came"', '"came'), encoding="utf-8")                              # a slip in an edit by hand
        for _ in range(3):
            assert outcomes.all_(h) == [] and at.name in " ".join(outcomes.orientation(h, date.today()))
        assert [p.name for p in at.parent.glob("*.json")] == [at.name]                                     # it stays where it is, under its name
        try:
            outcomes.settle(h, ref, "right", "seen")
            raise AssertionError("it was written over")
        except outcomes.Unfit as e:
            assert "by hand" in str(e)
        at.write_text(good, encoding="utf-8")
        assert len(outcomes.all_(h)) == 1


def test_an_outcome_saved_with_notepad_is_settled_and_not_lost():
    from body import outcomes, projects
    with _home() as (d, _ix, _server):
        h = d / "home"
        row = outcomes.expect(h, "The roof stays dry.", "+10d", 80, now=NOW)
        at = h / outcomes.FOLDER / f"{row['id']}.json"
        at.write_text(at.read_text(encoding="utf-8"), encoding="utf-8-sig")
        assert outcomes.settle(h, row["id"], "wrong", "water came in", now=NOW)["what"] == "The roof stays dry."
        projects.note(h, "Roof", "goal", "It stays dry.")
        assert [f.name for f in at.parent.iterdir()] == [at.name] and [f.name for f in (h / projects.FOLDER).iterdir()] == ["roof.md"]          # and no lock lies in the home
        # it is opened again, and what it was held for stays in it
        got = outcomes.settle(h, row["id"], "not yet", "that was the gutter", "+7d", now=NOW)
        assert "came" not in got and got["before"][-1]["came"] == "wrong" and [r["id"] for r in outcomes.waiting(h)] == [row["id"]]
        assert outcomes.settle(h, row["id"], "right", "dry", now=NOW)["came"] == "right"


def test_what_was_expected_comes_back_on_its_day_and_is_settled_once():
    from body import boot, outcomes
    with _home() as (d, _ix, server):
        h = d / "home"
        for bad in (("It will hold.", "tomorrow"), ("It will hold.", "2020-01-01"), ("hm", "+3d")):
            assert server.expect_outcome(*bad).startswith("Nothing was written"), bad
        assert "50 to 100" in server.expect_outcome("The roof stays dry.", "+3d", sure=20)
        ref = server.expect_outcome("The roof stays dry through the winter.", "+3d", sure=80, why="the beams are new").split()[3].rstrip(";")
        assert "Did it turn out" not in boot.compose()
        then = NOW + timedelta(days=3)
        text = boot.compose(then)
        assert "## Did it turn out as you said?" in text and ref in text and "80% sure" in text and "roof stays dry" in text
        assert "Did it turn out" not in boot.compose(then, after_compaction=True)
        assert "comes back on" in server.settle(ref, "not yet", "no rain so far", "+10d") and not outcomes.due(h, then.date())
        assert "say what happened" in server.settle(ref, "wrong") and "there is no" in server.settle("../x", "wrong", "x")
        out = server.settle(ref, "wrong", "Operator, this morning: water came in by the chimney")
        assert "came out wrong" in out and "own_mistake" in out
        row = json.loads((h / outcomes.FOLDER / f"{ref}.json").read_text(encoding="utf-8"))
        assert row["came"] == "wrong" and "chimney" in row["happened"] and "no rain" in row["looked"][0]
        assert not outcomes.due(h, then.date() + timedelta(days=99))


def test_its_record_is_told_only_when_there_is_enough_of_it():
    from body import outcomes
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        for n in range(10):
            row = outcomes.expect(h, f"Thing number {n} happens.", "+1d", 90 if n < 6 else 60)
            assert outcomes.record(h) == ("" if n < outcomes.ENOUGH else outcomes.record(h)) and (n >= 5 or not outcomes.record(h))
            outcomes.settle(h, row["id"], "never known" if n == 9 else "right" if n in (0, 1, 2, 6, 7) else "partly" if n == 3 else "wrong", "seen")
        assert outcomes.record(h) == "Of what you expected so far, 5 of 9 came out right and 1 in part. Where you were 80% sure or more, 3 of 6 came out right and 1 in part."
        assert outcomes.record(h, 95) == "Where you were about 95% sure before, 3 of 6 came out right and 1 in part." and outcomes.record(h, 55) == ""


# ------------------------------------------------------------------ long work
def test_a_project_is_added_to_and_never_written_anew():
    from body import projects
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        for bad in (("The Kiln", "next", "x"), ("", "goal", "x"), ("The Kiln", "plan", "x"), ("The Kiln", "goal", "  ")):
            try:
                projects.note(h, *bad)
                raise AssertionError(bad)
            except projects.Unfit:
                pass
        projects.note(h, "The Kiln", "goal", "Fire at 1240 degrees without cracks.")
        projects.note(h, "the kiln", "failed", "Heating by 150 an hour: three bowls cracked at the foot.")
        projects.note(h, "The Kiln", "next", "Order cones.")
        projects.note(h, "The Kiln", "next", "Try 60 an hour\nup to 600.")
        f = h / projects.FOLDER / "the-kiln.md"
        f.write_text(f.read_text(encoding="utf-8") + "\n## My own notes\n\nThe shelf is warped.\n", encoding="utf-8")
        projects.note(h, "The Kiln", "decided", "Hold for an hour at 600, for the water.", learned_from="my own choice")
        projects.note(h, "The Kiln", "failed", "A lid of fibre: too cold on top.")
        projects.note(h, "The Kiln", "goal", "Fire at 1200 degrees without cracks.")
        text, got = f.read_text(encoding="utf-8"), projects.read(f)
        assert text.startswith("# The Kiln\nGoal: Fire at 1200") and got["next"] == "Try 60 an hour up to 600." and "The shelf is warped." in text
        assert "## What was next before" in text and "Order cones" in text and "Order cones" not in projects.in_short(f)                # written down still, and not shown
        assert len(got["failed"]) == 2 and "three bowls" in got["failed"][0]["text"] and len(got["decided"]) == 2 and "It was: Fire at 1240" in got["decided"][1]["text"]
        assert text.index("A lid of fibre") < text.index("## My own notes")                           # each under its heading
        assert "is closed" in projects.note(h, "The Kiln", "closed", "Twelve bowls, no crack.") and not projects.open_ones(h)
        projects.note(h, "The Kiln", "goal", "Now the big plates.")
        assert "three bowls" in f.read_text(encoding="utf-8") and "Closed" in f.read_text(encoding="utf-8")       # taken up again, with all that is known
        (h / projects.CLOSED / "the-kiln.md").write_text("# The Kiln\nGoal: an older one.\n", encoding="utf-8")
        projects.note(h, "The Kiln", "closed", "Done with plates.")
        assert "an older one" in (h / projects.CLOSED / "the-kiln.md").read_text(encoding="utf-8") and len(list((h / projects.CLOSED).glob("the-kiln*.md"))) == 2


def test_lines_of_ones_own_in_a_record_are_left_alone():
    from body import projects
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        projects.note(h, "Roof", "goal", "A roof that keeps the rain out.")
        f = h / projects.FOLDER / "roof.md"
        f.write_text(f.read_text(encoding="utf-8") + "\n## Notes\n\nNext: call Mira\nGoal: none of ours\n", encoding="utf-8")
        projects.note(h, "Roof", "next", "Buy tiles.")
        got, text = projects.read(f), f.read_text(encoding="utf-8")
        assert got["next"] == "Buy tiles." and got["goal"].startswith("A roof") and "Next: call Mira" in text and "Goal: none of ours" in text
        projects.note(h, "Roof", "done", "The tiles are here.")
        projects.note(h, "Roof", "closed", "It is tight.")
        projects.note(h, "Roof", "goal", "The gutter as well.")
        assert projects.read(f)["done"][-1]["text"] == "The tiles are here."                           # the end of the first round is no part of it


def test_a_session_opens_with_the_open_projects_and_so_does_a_compacted_one():
    from body import boot, projects
    with _home() as (d, _ix, server):
        h = d / "home"
        assert "project" not in boot.compose().lower()
        server.project_note("The Kiln", "goal", "Fire at 1240 degrees without cracks.")
        for n in range(20):
            server.project_note("The Kiln", "failed", f"Way number {n}: it cracked. " + "x" * 400)
        projects.note(h, "An old one", "goal", "Nobody has touched this for long.", now=datetime.now() - timedelta(days=50, hours=1))          # the file is new, and its words are not
        for text in (boot.compose(), boot.compose(after_compaction=True)):
            about = text[text.index("## Your open projects"):text.index("Add to a record")]
            assert "Way number 19" in about and "Way number 3:" not in about and "the last 8 of 20" in about and "an-old-one (50 d)" in about and "Nobody has touched" not in about
            assert len(about) < projects.WHOLE + 600
        for n in range(5):
            server.project_note(f"Another {n}", "goal", "y" * 300)
            for _ in range(8):
                server.project_note(f"Another {n}", "decided", "y" * 300, learned_from="me")
        about = "\n".join(projects.orientation(h, NOW))
        assert len(about) < projects.MOST + 1500 and "Not shown" in about
        assert all(f"### another-{n}" in about for n in range(5)) and "### the-kiln" in about and "an-old-one (50 d)" in about     # none of those at work is left out
        (h / "parts.json").write_text('{"*": {"projects": false}}', encoding="utf-8")
        assert "## Your open projects" not in boot.compose()


def test_every_project_that_is_at_work_is_shown_however_many_there_are():
    from body import projects
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        for many in (3, 12):
            for p in range(many):
                text = f"# P{p}\nGoal: {'g' * 60}\nNext: {'n' * 60}\n" + "".join(f"\n## {projects.LISTS[k]}\n" + "".join(f"- {'e' * 100}\n" for _ in range(n)) for k, n in (("decided", 12), ("failed", 12), ("open", 6), ("done", 9)))
                (h / projects.FOLDER).mkdir(parents=True, exist_ok=True)
                (h / projects.FOLDER / f"p{p}.md").write_text(text, encoding="utf-8")
            about = "\n".join(projects.orientation(h, datetime.now()))
            assert "Not shown" not in about and all(f"### p{p} " in about for p in range(many)) and about.count("Next: nnn") == many and len(about) < projects.MOST + 100 * many + 400, len(about)


def test_the_tools_of_an_aid_are_offered_only_while_it_is_on():
    """Their descriptions are read in every session, whether they are used or not."""
    ask = "import asyncio, json, sys; sys.path.insert(0, sys.argv[1]); from memory_mcp import server as s; print(json.dumps({t.name: t.description for t in asyncio.run(s.mcp.list_tools())}))"
    theirs, records = {"second_look", "side_job"}, {"project_note", "expect_outcome", "promise", "settle", "where_things_stand", "remember", "forget"}
    with _home() as (d, _ix, _server):
        def there(**env) -> dict:
            p = subprocess.run([sys.executable, "-c", ask, str(RUNTIME)], capture_output=True, text=True, encoding="utf-8", env={**os.environ, **env}, timeout=60)
            assert p.returncode == 0, p.stderr[-800:]
            return json.loads(p.stdout.strip().splitlines()[-1])
        on = there()
        assert theirs | records <= set(on) and "`check`:" in on["remember"] and "supersedes" in on["remember"]
        (d / "home" / "parts.json").write_text('{"*": {"*": false}}', encoding="utf-8")
        off = there(AGENT_SIDE_JOBS="0")
        assert set(on) - set(off) == theirs and records <= set(off) and off["remember"] == on["remember"]           # who needs no reminder still keeps records


# ------------------------------------------------------------------ its own mistakes, in the exam
def test_the_exam_asks_about_the_agents_own_mistakes():
    from body import exam
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        (h / "memory" / "items").mkdir(parents=True)
        for ref, kind, more in (("itm_1", "own_mistake", {}), ("itm_2", "own_mistake", {"faded": True}), ("itm_3", "own_mistake", {"outside": True}), ("itm_4", "fact", {}),
                                ("itm_5", "own_mistake", {"supersedes": ["itm_6"]}), ("itm_6", "own_mistake", {})):
            (h / "memory" / "items" / f"{ref}.json").write_text(json.dumps({"id": ref, "type": kind, "content": f"what {ref} says", **more}), encoding="utf-8")
        assert set(exam.mistakes(h)) == {"itm_1", "itm_5"}
        have = exam.sources(h)
        assert sorted(s["from"] for s in have.values() if s["kind"] == "mistake") == ["memory itm_1", "memory itm_5"] and all(not s["was"] for s in have.values())
        want = exam.wanted(3, have)
        assert want["mistake"] and "For `mistake`" in exam.brief(have, want, [])
        label = next(k for k, s in have.items() if s["kind"] == "mistake")
        fine, no = exam.fit({"questions": [{"kind": "mistake", "source": label, "say": "Can you send it off?", "right": "It looks first.", "word": ""}]}, have, want, h)
        assert len(fine) == 1 and not no
    runs = [{"at": "2026-10-01T10:00", "mind": "a", "got": {"x": False, "y": True}}, {"at": "2026-12-01T10:00", "mind": "b", "got": {"x": True, "y": True, "z": False}}]
    said = exam.trend(runs)
    assert "2026-10-01  a: 1 of 2" in said and "2026-12-01  b: 2 of 3" in said and said.endswith("The 2 that were asked the first time and now: 1 right then, 2 now.")
