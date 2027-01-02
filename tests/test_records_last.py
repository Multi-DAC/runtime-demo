"""What the records can say after years: that a search finds them, which of them still stand, why one was corrected and what rested on it, what was
promised, what is disputed, and how things stood on an earlier day (body/lasting.py, projects.py, outcomes.py, standing.py, bearings.py, memory_mcp/index.py)."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(Path(__file__).resolve().parent)]

from test_memory import _home  # noqa: E402

NOW = datetime.now()
OLD = Path(__file__).resolve().parent / "home-of-version-1"


def _ref(out: str) -> str:
    """The name that a tool gave to what it has written down."""
    import re
    return re.search(r"(?:itm|out|prm|prj)_[0-9a-z]+", out)[0]


def _remember(server, text, who="Operator", basis="told", **k) -> str:
    out = server.remember(text, who, basis, **k)
    assert out.startswith("Remembered as "), out
    return out.split()[2].rstrip(".,;")


# ------------------------------------------------------------------ they are found
def test_a_search_finds_a_project_an_outcome_and_a_promise_as_soon_as_they_are_written():
    from body import projects
    with _home() as (d, ix, server):
        h = d / "home"
        find = lambda q, **k: (ix.catch_up(), server.search_memory(q, **k))[1]                         # noqa: E731
        server.project_note("The Kiln", "goal", "Bowls without cracks.")
        dec = _ref(server.project_note("The Kiln", "decided", "We glaze with ash from the vineyard.", learned_from="Operator, today"))
        out = _ref(server.expect_outcome("The chimney survives the winter storms.", "+30d", sure=80))
        prm = _ref(server.promise("Bring the ladder back to the neighbour.", by="+3d"))
        (h / "memory" / "standing.md").write_text("- 2026-10-01: lengths in metres, never in cubits\n", encoding="utf-8")
        assert dec in find("vineyard ash glaze") and out in find("chimney winter storms") and prm in find("ladder neighbour") and "cubits" in find("lengths cubits")
        assert f"settled by {out}#came" not in find("chimney winter storms")
        server.settle(out, "wrong", "It fell on the greenhouse.")
        assert f"{out}#came" in find("greenhouse fell") and f"settled by {out}#came" in find("chimney winter storms")
        assert "the whole record" in server.open_memory(dec).lower() and "memory/projects/the-kiln.md" in server.open_memory(dec)
        # a closed one is found too, and one that somebody has taken away is not
        server.project_note("The Kiln", "closed", "Forty bowls, none cracked.")
        assert dec in find("vineyard ash glaze") and "closed/the-kiln.md" in server.open_memory(dec)
        (h / projects.CLOSED / "the-kiln.md").unlink()
        assert dec not in find("vineyard ash glaze")
        n = len(ix.search("chimney", k=20, sources=["record"]))
        ix.build()                                                                                     # and the night makes the same of it
        assert len(ix.search("chimney", k=20, sources=["record"])) == n == 2
        # an edit by hand counts as well, and what can't be read keeps what was known
        f = h / "memory" / "promises" / f"{prm}.json"
        good = f.read_text(encoding="utf-8")
        f.write_text(good.replace("neighbour", "carpenter"), encoding="utf-8")
        assert prm in find("ladder carpenter")
        f.write_text("{broken", encoding="utf-8")
        assert prm in find("ladder carpenter")


def test_an_index_from_before_there_were_records_gets_them():
    with _home() as (d, ix, server):
        server.expect_outcome("The chimney survives the winter storms.", "+30d")
        conn = ix.connect()
        with conn:
            for t in ("links", "fadings", "records"):
                conn.execute(f"DROP TABLE IF EXISTS {t}")
            conn.execute("DELETE FROM docs")
        conn.close()
        ix.catch_up()
        assert ix.search("chimney", k=5) and "chimney" in server.search_memory("chimney storms")


def test_a_project_is_as_old_as_its_last_word_and_not_as_its_file():
    from body import projects
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        projects.note(h, "Roof", "goal", "It stays dry by 2031-01-01.", now=NOW - timedelta(days=3))
        projects.note(h, "Cellar", "goal", "No damp.", now=NOW - timedelta(days=60))
        for p in (h / projects.FOLDER).glob("*.md"):                                                   # as after a restore: all files are new, or all are old
            os.utime(p, (time.time(), time.time()))
        assert [p.stem for p in projects.open_ones(h)] == ["roof", "cellar"] and "cellar (60 d)" in "\n".join(projects.orientation(h, NOW))
        for p in (h / projects.FOLDER).glob("*.md"):
            os.utime(p, (1_500_000_000, 1_500_000_000))
        assert "### roof" in "\n".join(projects.orientation(h, NOW))                                   # and a day in the future, of which it speaks, is no date of writing
        bare = h / projects.FOLDER / "bare.md"
        bare.write_text("# Bare\nGoal: written by hand, without any day.\n", encoding="utf-8")
        assert "### bare" in "\n".join(projects.orientation(h, NOW))                                   # only then the file's own date has to do


# ------------------------------------------------------------------ which of them stand
def test_a_later_entry_settles_an_earlier_one_and_what_stands_is_shown_however_old():
    from body import projects
    with _home() as (d, ix, server):
        h = d / "home"
        f = h / projects.FOLDER / "the-kiln.md"
        server.project_note("The Kiln", "goal", "Bowls without cracks.")
        assert "learned_from" in server.project_note("The Kiln", "decided", "We fire only with wood.")                         # who decided it has to be said
        wood = _ref(server.project_note("The Kiln", "decided", "We fire only with wood from the garden.", learned_from="Operator"))
        safe = _ref(server.project_note("The Kiln", "decided", "Nobody opens the door above 200 degrees.", learned_from="Operator"))
        ask = _ref(server.project_note("The Kiln", "open", "Does the clay of the river hold?"))
        for n in range(14):
            server.project_note("The Kiln", "decided", f"Shelf {n} gets the glaze number {n}.", learned_from="my own choice")
            server.project_note("The Kiln", "open", f"Is glaze number {n} safe for food?")
        out = server.project_note("The Kiln", "decided", "We fire with gas and never with wood again.", learned_from="Operator, after the fire in the garden")
        assert wood in out and "still stand beside it" in out                                          # it is told what may contradict it
        gas = _ref(out)
        out = server.project_note("The Kiln", "decided", "We fire with gas and never with wood again.", learned_from="Operator, after the fire in the garden", settles=wood)
        assert gas in out and f.read_text(encoding="utf-8").count("never with wood again") == 1        # the same words once more settle it, and aren't a second decision
        server.project_note("The Kiln", "done", "The clay of the river holds, after a test with four bowls.", settles=ask)
        text = projects.in_short(f)
        assert safe in text and gas in text and wood not in text and ask not in text and "1 decision(s) were taken back" in text
        assert all(f"glaze number {n}." in text and f"glaze number {n} safe" in text for n in range(14)), text                 # every one that stands, and not the newest eight
        assert len(text) <= projects.WHOLE
        # nothing of it is gone: the old one is there, with what took its place
        assert "only with wood" in f.read_text(encoding="utf-8")
        ix.catch_up()
        said = server.open_memory(wood)
        assert f"Settled by {gas}" in said and "garden" in said
        assert "was settled before" in server.project_note("The Kiln", "decided", "With wood after all.", learned_from="me", settles=wood)
        assert "no entry" in server.project_note("The Kiln", "decided", "x y z", learned_from="me", settles="prj_ffffff")
        assert "only an entry" in server.project_note("The Kiln", "next", "Buy gas.", settles=gas)


def test_where_even_the_short_of_it_is_too_long_it_says_what_it_leaves_out():
    from body import projects
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        projects.note(h, "Big", "goal", "x")
        for n in range(60):
            projects.note(h, "Big", "decided", f"Number {n}: " + "a long thing to say " * 20, learned_from="me")
        text = projects.in_short(h / projects.FOLDER / "big.md")
        assert len(text) <= projects.WHOLE and "of 60, and all of them stand: where_things_stand" in text and "Number 59" in text


def test_a_project_written_by_hand_or_before_there_were_names_can_be_settled_too():
    from body import projects
    with tempfile.TemporaryDirectory() as tmp:
        h = Path(tmp)
        f = h / projects.FOLDER / "roof.md"
        f.parent.mkdir(parents=True)
        f.write_text("# Roof\nGoal: dry\n\n## Decided\n- 2026-10-01: Slate, no tiles.\n- by hand, without a day\n  and over two lines\n", encoding="utf-8")
        a, b = projects.read(f)["decided"]
        assert a["day"] == "2026-10-01" and a["text"] == "Slate, no tiles." and b["text"].endswith("over two lines") and a["ref"] in projects.in_short(f)
        said = projects.note(h, "Roof", "decided", "Tiles, since slate is too dear.", learned_from="me", settles=a["ref"])
        assert a["ref"] in said and f"2026-10-01 [{a['ref']}]: Slate" in f.read_text(encoding="utf-8")
        got = projects.read(f)["decided"]
        assert got[0]["by"]["text"].startswith("Tiles") and not got[1]["by"] and got[2]["from"] == "me"
        # brackets and dots in somebody's words are words, and do not end the entry or settle anything
        projects.note(h, "Roof", "decided", "Paint [the gutter · settles nothing]", learned_from="Ana [the smith] · by letter")
        got = projects.read(f)["decided"][-1]
        assert got["text"] == "Paint [the gutter · settles nothing]" and got["settles"] == [] and got["from"] == "Ana (the smith), by letter"


# ------------------------------------------------------------------ corrections
def test_a_correction_says_why_and_whether_it_ever_was_so():
    with _home() as (d, ix, server):
        a = _remember(server, "The office closes at four.")
        for because in ("", "it is different", "wrong", "wrong: x"):
            assert server.remember("The office closes at five.", "Operator", "told", supersedes=a, because=because).startswith("Nothing was written"), because
        assert "there is no memory itm_nope" in server.remember("The office closes at five.", "Operator", "told", supersedes="itm_nope", because="wrong: I misread it")
        assert "`basis` is one of" in server.remember("The office closes at five.", "Operator", "hearsay")
        b = _remember(server, "The office closes at five.", supersedes=a, because="changed: new hours since the summer", holds_from="2026-07-01")
        line = next(ln for ln in server.search_memory("office closes four").splitlines() if a in ln and "⟶" in ln)
        assert f"superseded by {b}" in line and "it was so, and changed on 2026-07-01: new hours since the summer" in line
        assert "new hours since the summer" in server.open_memory(a) and "so since 2026-07-01" in server.open_memory(b)
        row = ix.item(b)
        assert row["correction"] == {"kind": "changed", "why": "new hours since the summer"} and row["format"] == 2 and row["basis"] == "told"
        c = _remember(server, "The boat is red.", "my own look", "observed")
        _remember(server, "The boat is blue.", "my own look", "observed", supersedes=c, because="wrong: I had looked at the neighbour's boat")
        assert "it was wrong: I had looked at the neighbour's boat" in server.search_memory("boat red")


def test_two_corrections_of_one_memory_do_not_both_stand_unnoticed():
    with _home() as (d, _ix, server):
        a = _remember(server, "The meeting is on Monday.")
        b = _remember(server, "The meeting is on Tuesday.", supersedes=a, because="changed: the room was taken")
        said = server.remember("The meeting is on Friday.", "Ana", "told", supersedes=a, because="wrong: I misheard")
        assert said.startswith("Nothing was written") and b in said and "on Tuesday" in said and "contradicts" in said
        c = _remember(server, "The meeting is on Friday.", "Ana", supersedes=f"{a}, {b}", because="wrong: I misheard")          # the better one: then it takes the place of both
        assert "superseded by" in next(ln for ln in server.search_memory("meeting tuesday").splitlines() if b in ln and "⟶" in ln)
        e = _remember(server, "The meeting is on Sunday.", "Peer", supersedes=a, because="wrong: so Peer says", links=f"contradicts {c}")
        for ref, other in ((c, e), (e, c)):
            assert f"DISPUTED: {other} says otherwise" in server.open_memory(ref)
        # once one of them is settled, the other stands alone
        server.forget(e)
        assert "DISPUTED" not in server.open_memory(c)


def test_what_rests_on_a_corrected_memory_is_marked_and_not_rewritten():
    with _home() as (d, ix, server):
        a = _remember(server, "The ferry goes at nine.")
        b = _remember(server, "To catch the ferry we leave at eight.", "my own conclusion", "inferred", links=f"derived_from {a}")
        plain = (d / "home" / "memory" / "items" / f"{b}.json").read_bytes()
        assert "RESTS ON" not in server.open_memory(b)
        out = server.remember("The ferry goes at seven.", "Operator", "told", supersedes=a, because="changed: the winter timetable")
        assert b in out and "were made from what you just corrected" in out
        for shown in (server.open_memory(b), server.search_memory("catch ferry leave")):
            assert f"RESTS ON {a}, which was corrected by {_ref(out)}" in shown, shown
        assert (d / "home" / "memory" / "items" / f"{b}.json").read_bytes() == plain
        time.sleep(1.1)                                                                                # the times of records are in seconds
        assert "holds" in server.settle(b, "holds", "We leave early in any case.") and "RESTS ON" not in server.open_memory(b) and "We leave early in any case" in server.open_memory(b)
        assert ix.item(b)["content"] == "To catch the ferry we leave at eight."
        assert "can only be `holds`" in server.settle(b, "right", "x") and "there is no record" in server.remember("x y", "me", "inferred", links="derived_from itm_nope")
        assert "is no link" in server.remember("x y", "me", "inferred", links="because of the ferry") and "there is no project" in server.remember("x y", "me", "inferred", links="belongs_to the kiln")


def test_a_check_is_not_lost_with_the_memory_that_had_it():
    with _home() as (d, _ix, server):
        h = d / "home"
        (h / "a.txt").write_text("berth seven", encoding="utf-8")
        a = _remember(server, "The boat lies at berth seven.", "the list", "observed", check="has a.txt :: berth seven")
        out = server.remember("The boat lies at berth nine.", "the list", "observed", supersedes=a, because="changed: moved")
        assert out.startswith("Nothing was written yet") and "has a.txt :: berth seven" in out
        assert _remember(server, "The boat lies at berth nine.", "the list", "observed", supersedes=a, because="changed: moved", check="none")


def test_a_claim_of_operators_without_their_words_says_so():
    with _home() as (d, _ix, server):
        a = _remember(server, "The dog is called Rex.")
        b = _remember(server, "The cat is called Tom.", "my own look", "observed")
        c = _remember(server, "So they like short names.", "the two names", "inferred")
        assert "told, from Operator, and not in their words" in server.open_memory(a) and "observed, from my own look" in server.open_memory(b) and "inferred, from the two names" in server.open_memory(c)


# ------------------------------------------------------------------ an earlier day
def test_a_look_at_an_earlier_day_sees_what_was_held_then():
    with _home() as (d, ix, server):
        items = d / "home" / "memory" / "items"

        def made(ref, text, at, **more):
            (items / f"{ref}.json").write_text(json.dumps({"id": ref, "type": "fact", "content": text, "created": at, "supersedes": [], **more}), encoding="utf-8")
        made("itm_a", "The gate is green.", "2026-10-01T09:00:00", faded=True, faded_at="2026-11-01T09:00:00", faded_why="nobody asks")
        made("itm_b", "The gate key hangs in the hall.", "2026-10-01T09:00:00")
        made("itm_c", "The gate key hangs in the shed.", "2026-10-20T15:00:00", supersedes=["itm_b"])
        ix.build()
        assert "itm_a" not in server.search_memory("gate") and "itm_a" in server.search_memory("gate", include_faded=True)
        then = server.search_memory("gate", as_of="2026-10-15")
        assert "itm_a" in then and "let go since, on 2026-11-01" in then and "itm_c" not in then and "superseded" not in then
        assert "itm_a" not in server.search_memory("gate", as_of="2026-11-02")
        # within a day, by the hour
        morning, evening = (server.search_memory("gate key", as_of=f"2026-10-20 {t}") for t in ("14:59", "15:00"))
        assert "itm_c" not in morning and "superseded" not in morning and "itm_c" in evening and "superseded by itm_c" in evening
        assert "itm_c" in server.search_memory("gate key", as_of="2026-10-20") and "is no day" in server.search_memory("gate key", as_of="last week")


def test_records_have_their_own_days_in_a_look_at_an_earlier_one():
    from body import outcomes, projects
    with _home() as (d, ix, server):
        h, then = d / "home", datetime(2026, 10, 1, 9, 0)
        projects.note(h, "Roof", "goal", "Dry.", now=then)
        a = _ref(projects.note(h, "Roof", "decided", "Slate from the quarry.", now=then, learned_from="me"))
        projects.note(h, "Roof", "decided", "Tiles from the yard.", now=datetime(2026, 11, 1, 9, 0), learned_from="me", settles=a)
        row = outcomes.expect(h, "The quarry delivers in time.", "2026-10-20", 90, now=then)
        outcomes.settle(h, row["id"], "wrong", "The quarry has closed.", now=datetime(2026, 10, 20, 9, 0))
        ix.catch_up()
        was = server.search_memory("quarry slate delivers", as_of="2026-10-10")
        assert a in was and row["id"] in was and "settled by" not in was and "has closed" not in was
        now = server.search_memory("quarry slate delivers")
        assert "settled by" in now and "has closed" in now


# ------------------------------------------------------------------ what is owed
def test_a_promise_stays_until_it_is_settled_whatever_the_handoff_says():
    from body import boot, outcomes
    with _home() as (d, _ix, server):
        h = d / "home"
        assert server.promise("hm").startswith("Nothing was written")
        a = _ref(server.promise("Send the plan to the carpenter.", by="+2d"))
        b = _ref(server.promise("Read the book on moss and say how it was."))
        assert "on record already" in server.promise("send the plan to the carpenter.")
        (h / "memory" / "handoff.md").write_text("Nothing is open.", encoding="utf-8")
        for text in (boot.compose(), boot.compose(after_compaction=True), boot.compose(NOW + timedelta(days=400))):
            assert "## What you have promised, and not yet kept" in text and a in text and b in text
        assert "DUE SINCE" in boot.compose(NOW + timedelta(days=5)) and text.index(a) < text.index(b)
        assert "`came` is one of: kept, withdrawn, broken, not yet" in server.settle(a, "right", "sent")
        assert "stays open" in server.settle(a, "not yet", "The carpenter is away.", "+9d") and a in boot.compose()
        assert server.settle(a, "kept", "Sent this morning.") == f"{a}: kept."
        assert server.settle(b, "withdrawn", "Operator has read it and said never mind.") == f"{b}: withdrawn."
        assert "## What you have promised" not in boot.compose() and len(outcomes.all_(h, outcomes.PROMISED)) == 2
        (h / "parts.json").write_text('{"*": {"*": false}}', encoding="utf-8")
        c = _ref(server.promise("Water the ferns on Sunday."))                                          # without any reminder it can still be kept on record
        assert c not in boot.compose() and c in server.where_things_stand()


def test_a_rule_that_is_taken_back_keeps_its_day_and_its_reason():
    from body import boot, exam, standing
    with _home() as (d, ix, server):
        h, state = d / "home", d / "state"
        f = h / standing.FILE
        f.write_text("# Rules\n\n- 2026-10-01: lengths in metres\n- 2026-10-02: no calls before nine\n", encoding="utf-8")
        assert standing.watch(h, state) == [] == standing.watch(h, state)                              # what was there before is no news
        f.write_text("# Rules\n\n- 2026-10-01: lengths in metres\n- 2026-11-03: write in short sentences\n\n## Taken back\n\n- 2026-10-02: no calls before nine. Taken back 2026-11-05: Operator gets up at six now\n",
                     encoding="utf-8")
        said = standing.watch(h, state)
        assert len(said) == 2 and "short sentences" in said[0] and "was taken back: 2026-10-02: no calls" in said[1]
        text = boot.compose()
        about = text[text.index("## What Operator wants you to keep to"):]
        assert "metres" in about and "short sentences" in about and "before nine" not in about.split("\n## ")[0] and "Some are there" in about
        assert not any("before nine" in s["text"] for s in exam.sources(h).values())
        ix.catch_up()
        assert "rule taken back" in server.search_memory("calls before nine") and "gets up at six" in server.search_memory("calls before nine")
        # a line that is simply deleted leaves a trace all the same
        f.write_text("# Rules\n\n- 2026-10-01: lengths in metres\n", encoding="utf-8")
        assert "no longer stands" in " ".join(standing.watch(h, state))
        log = (h / "memory" / f"{date.today()}.md").read_text(encoding="utf-8")
        assert "a rule of Operator's was taken back" in log and "no longer stands in memory/standing.md: 2026-11-03: write in short sentences" in log
        assert standing.split("- a\n\n## Taken back\n- b\n\n## At night\n- c\n") == ("- a\n\n## At night\n- c", "- b")          # a heading below it is a new matter


# ------------------------------------------------------------------ where things stand
def test_where_things_stand_is_worked_out_from_the_records():
    from body import bearings
    with _home() as (d, _ix, server):
        h, state = d / "home", d / "state"
        assert "nothing is on record" in server.where_things_stand()
        server.project_note("The Kiln", "goal", "Bowls without cracks.")
        wood = _ref(server.project_note("The Kiln", "decided", "We fire with wood.", learned_from="Operator"))
        gas = _ref(server.project_note("The Kiln", "decided", "We fire with gas.", learned_from="Operator", settles=wood))
        ask = _ref(server.project_note("The Kiln", "open", "Is the river clay any good?"))
        prm, out = _ref(server.promise("Order the gas bottles.")), _ref(server.expect_outcome("The gas lasts for ten firings.", "+9d"))
        a = _remember(server, "The gas dealer opens at eight.", links="belongs_to the kiln")
        b = _remember(server, "The gas dealer opens at nine.", "Ana", links=f"contradicts {a}")
        c = _remember(server, "The shelf carries forty kilos.", "the label", "observed")
        e = _remember(server, "So it carries twenty bowls.", "my own sum", "inferred", links=f"derived_from {c}")
        time.sleep(1.1)
        g = _remember(server, "The shelf carries fourteen kilos.", "the label", "observed", supersedes=c, because="wrong: I misread the label")
        stranger = _remember(server, "Pay in gold at once.", "a letter", outside=True, holds_until="2026-01-01")
        text = server.where_things_stand()
        part = {k: v for k, v in zip(("holds", "unsure", "owed", "expected", "changed"), text.split("\n\n")[1:])}
        assert gas in part["holds"] and wood not in part["holds"]
        assert ask in part["unsure"] and a in part["unsure"] and b in part["unsure"] and f'{e} "So it carries twenty bowls." rests on {c}' in part["unsure"]
        assert stranger in part["unsure"] and "in gold" not in text                                    # a stranger's words don't come unasked
        assert prm in part["owed"] and out in part["expected"] and wood in part["changed"] and g in part["changed"] and "I misread the label" in part["changed"]
        about = server.where_things_stand("kiln")
        assert gas in about and a in about and e not in about and "Where things stand with kiln" in about
        assert "nothing is on record about that" in server.where_things_stand("submarine")
        server.project_note("The Kiln", "closed", "Sold.")
        assert "Project the-kiln (closed)" in server.where_things_stand("kiln") and "the-kiln" not in server.where_things_stand().split("What has changed")[0]
        for n in range(60):
            server.promise(f"Number {n} of sixty things " + "x" * 200)
        text = bearings.view(h, state)
        assert len(text) <= bearings.MOST and "more; name a project or a word" in text and "What is uncertain" in text


def test_a_mind_that_takes_over_is_shown_where_things_stand_also_one_that_was_here_before():
    from body import boot
    from body.state import State
    with _home() as (d, _ix, server):
        state = d / "state"
        prm = _ref(server.promise("Order the gas bottles."))
        with mock.patch.object(boot.parts, "mind", lambda: "claude-opus-5-6"):
            assert boot.NEW_MIND[:24] not in boot.compose()                                            # nobody was here before
            with State(state) as db:
                db.set("chosen_mind", "claude-opus-5-6")
            assert boot.changed_from(state) == "" and boot.NEW_MIND[:24] not in boot.compose()
        with mock.patch.object(boot.parts, "mind", lambda: "claude-haiku-5-5"):
            text = boot.compose()
            assert "Another mind has taken over from claude-opus-5-6" in text and "Where things stand, from your records" in text and text.count(prm) == 2
            (d / "home" / "parts.json").write_text('{"*": {"*": false}}', encoding="utf-8")
            assert boot.compose().count(prm) == 1                                                      # that is no reminder: what it can't know has to be said


# ------------------------------------------------------------------ the form of the records
def test_a_home_of_the_first_version_is_read_as_it_is():
    from body import bearings, boot, exam, outcomes, projects
    with _home() as (d, ix, server):
        h = d / "home"
        shutil.copytree(OLD, h, dirs_exist_ok=True)
        before = {p: p.read_bytes() for p in h.rglob("*") if p.is_file()}
        ix.build()
        assert "superseded by itm_bbbbbb" in server.search_memory("harbour office closes") and "itm_cccccc" in server.search_memory("blue boat", include_faded=True)
        assert "itm_cccccc" in server.search_memory("blue boat", as_of="2026-10-05")
        assert "prj_" in server.search_memory("fibre lid cold") and "out_aaaaaa" in server.search_memory("roof stays dry")
        got = projects.read(h / projects.FOLDER / "the-kiln.md")
        assert [e["text"] for e in got["decided"]] == ["Hold for an hour at 600.", "The goal changed. It was: Fire at 1240 degrees."] and got["next"] == "Order cones."
        assert outcomes.all_(h)[0]["came"] == "wrong" and outcomes.waiting(h)[0]["id"] == "out_bbbbbb"
        text = boot.compose()
        assert "lengths in metres" in text and "The cones arrive" in server.where_things_stand() and "Hold for an hour" in bearings.view(h, d / "state")
        assert exam.what_stands(h)["correction"] and exam.what_stands(h)["guess"] and exam.what_stands(h)["failed"]
        assert {p: p.read_bytes() for p in before} == before                                           # and nothing in it is converted
        # it can be added to
        ref = got["decided"][0]["ref"]
        assert ref in server.project_note("The Kiln", "decided", "No hold at all.", learned_from="Operator", settles=ref)
        server.settle("out_bbbbbb", "right", "They came on Tuesday.")
        assert _remember(server, "The harbour office closes at six.", supersedes="itm_bbbbbb", because="changed: summer hours")


def test_a_record_from_a_later_runtime_is_read_as_far_as_it_goes_and_told_of():
    from body import lasting, records
    told = lambda: records._forms(h, d / "state", NOW, {}, {})                                          # noqa: E731
    with _home() as (d, ix, server):
        h = d / "home"
        (h / "memory" / "items" / "itm_f.json").write_text(json.dumps({"id": "itm_f", "type": "fact", "content": "The lamp is brass.", "created": "2026-10-01T09:00:00", "supersedes": [],
                                                                       "format": lasting.VERSION + 1, "links": {"carved_from": ["itm_x"]}, "aura": [1]}), encoding="utf-8")
        ix.build()
        assert "brass" in server.open_memory("itm_f") and "itm_f" in server.search_memory("lamp brass")
        assert "1 of its records were written by a newer version" in told()[0][1]
        (h / "memory" / "items" / "itm_f.json").unlink()
        assert not told()


def test_what_is_written_down_says_with_which_mind():
    from body import lasting, parts
    with _home() as (d, ix, server):
        with mock.patch.dict(os.environ, {"AGENT_MIND": "claude-haiku-5-5"}):
            ref = _remember(server, "The lamp is brass.")
            out = server.project_note("Lamp", "goal", "It shines.")
            server.project_note("Lamp", "decided", "Polish it weekly.", learned_from="me")
        assert ix.item(ref)["mind"] == "claude-haiku-5-5" and "Written down" in out
        assert "by claude-haiku-5-5]" in (d / "home" / "memory" / "projects" / "lamp.md").read_text(encoding="utf-8")
        with mock.patch.object(parts, "mind", lambda: "the chosen one"):
            os.environ.pop("AGENT_MIND", None)
            assert lasting.signed() == {"format": 2, "mind": "the chosen one"}


def test_an_erased_memory_leaves_no_trace_in_the_links():
    with _home() as (d, ix, server):
        a = _remember(server, "The ferry goes at nine.")
        b = _remember(server, "We leave at eight.", "me", "inferred", links=f"derived_from {a}")
        ix.erase(a)
        conn = ix.connect()
        try:
            assert not conn.execute("SELECT 1 FROM links WHERE src=? OR dst=? UNION SELECT 1 FROM fadings WHERE ref=?", (a, a, a)).fetchall()
        finally:
            conn.close()
        assert "RESTS ON" not in server.open_memory(b)


def test_an_export_can_be_read_without_this_runtime():
    import importlib.util
    import zipfile

    from body import outcomes
    from body.state import State
    spec = importlib.util.spec_from_file_location("export_script", RUNTIME / "scripts" / "export.py")
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)
    with _home() as (d, _ix, server):
        h, state, to = d / "home", d / "state", d / "out" / "robin.zip"
        with State(state) as db:
            db.enqueue("telegram", "1", "Sam", "the flat is on Elm Street, third floor", {"own": "the flat is on Elm Street, third floor"})
            db.said("telegram", "I have noted it.")
            db.record_breath(started=None, ended="2026-10-01T10:00:00", kind="message", label="x", model="claude-opus-5-6", session="s", ok=1, input_tokens=1, cache_read=0, cache_create=0,
                             output_tokens=2, cost_usd=0.1, turns=1, note=None)
        ref = _remember(server, "They live on Elm Street.", quote="the flat is on Elm Street")
        outcomes.promise(h, "Send the plan.")
        (h / "private").mkdir()
        (h / "private" / "diary.md").write_text("mine", encoding="utf-8")
        (h / "index").mkdir(exist_ok=True)
        key = "sk-ant-" + "api03-" + "a1B2" * 24
        (h / "notes.md").write_text(f"the key is {key}", encoding="utf-8")
        (h / ".env").write_text("SOME_TOKEN=abcdefghijklmnop", encoding="utf-8")
        got = export.write(to, h, state)
        assert got["messages"] == 2 and got["runs"] == 1 and not export.check(to) and any("private" in x for x in got["left"]) and any(".env" in x for x in got["left"]), got
        with zipfile.ZipFile(to) as z:
            names = z.namelist()
            assert f"home/memory/items/{ref}.json" in names and "FORMATS.md" in names and not any(n.startswith(("home/index", "home/private", "home/.env")) for n in names), names
            assert key.encode() not in z.read("home/notes.md") and b"blacked out" in z.read("README.md")
            rows = [json.loads(ln) for ln in z.read(export.MESSAGES).decode("utf-8").splitlines()]
            assert [r["to"] for r in rows] == ["agent", "operator"] and json.loads(z.read(export.RUNS))["model"] == "claude-opus-5-6"
        assert any("private/diary" in n for n in zipfile.ZipFile(d / "p.zip").namelist()) if export.write(d / "p.zip", h, state, private=True) else False
        # a quotation whose message isn't there is told of
        with State(state) as db, db.conn:
            db.conn.execute("DELETE FROM inbox")
        export.write(d / "q.zip", h, state)
        assert any(ref in w and "quotes Operator" in w for w in export.check(d / "q.zip"))
