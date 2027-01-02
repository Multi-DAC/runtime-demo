"""What a search shows beside an old log, what a clerk finds that nobody wrote down, and the gaps that two readers found in the records
(memory_mcp/newer.py, body/overlooked.py, body/records.py, scripts/export.py)."""
from __future__ import annotations

import json
import os
import sqlite3
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from here import RUNTIME  # noqa: F401 — puts the runtime on the path
from test_body import _Failing, _fake_body
from test_memory import _home
from test_parts import _leaving, _script
from test_records import _commit, _life, _told
from test_records_last import _ref, _remember

from body import daylog, records
from body.state import State


def _log(home: Path, day: date, *entries: tuple[str, str, str]) -> None:
    f = home / "memory" / f"{day}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"# {day}\n\n" + "".join(f"**{at}** — {who}: {text}\n\n" for at, who, text in entries), encoding="utf-8")


def _said(state: Path, at: datetime, text: str, own: str | None = None) -> None:
    with State(state) as db, db.conn:
        db.conn.execute("INSERT INTO inbox(received, channel, text, meta) VALUES (?,?,?,?)", (at.isoformat(timespec="seconds"), "telegram", text, json.dumps({"own": text if own is None else own})))


# ------------------------------------------------------------------ an old log, and what stands now
def test_a_log_that_says_what_was_corrected_later_is_shown_with_what_stands_now():
    with _home() as (d, ix, server):
        h, before = d / "home", date.today() - timedelta(days=20)
        _log(h, before, ("09:00:00", "Operator", "The bakery on Mill Street closes at six, so I went there after work."), ("09:05:00", "Agent", "The library is open until nine."))
        (h / "memory" / "daily-summaries").mkdir(parents=True, exist_ok=True)
        (h / "memory" / "daily-summaries" / f"{before}-summary.md").write_text("# a day\n\nOperator said that the bakery on Mill Street closes at six. They bought bread.\n", encoding="utf-8")
        ix.build()
        old = _remember(server, "The bakery on Mill Street closes at six.")
        assert "Since then" not in server.search_memory("bakery Mill Street closes")
        new = _remember(server, "The bakery on Mill Street closes at four.", supersedes=old, because="changed: new owners")
        found = server.search_memory("bakery Mill Street closes")
        for row in (r for r in found.split("\n- ") if "[daily/" in r or "[summary/" in r):
            assert f"Since then, on {date.today()}: {new} The bakery on Mill Street closes at four." in row, found
        assert found.count("Since then") >= 2 and "Since then" not in server.search_memory("library open until nine")
        last = _remember(server, "The bakery on Mill Street has closed for good.", supersedes=new, because="changed: they gave up")
        found = server.search_memory("bakery Mill Street closes at six")
        assert f"Since then, on {date.today()}: {last}" in found                                       # what stands now, and not what came in between
        assert "Since then" not in server.search_memory("bakery Mill Street closes at six", as_of=str(before + timedelta(days=1)))          # nobody knew it then
        ref = next(r.split("] ")[1].split()[0] for r in found.split("\n- ") if "[daily/" in r)
        assert f"{last} The bakery on Mill Street has closed for good." in server.open_memory(ref)


def test_a_log_of_the_day_of_the_correction_and_one_that_knows_of_it_are_left_alone():
    with _home() as (d, ix, server):
        h = d / "home"
        _log(h, date.today(), ("09:00:00", "Operator", "The bakery on Mill Street closes at six."))
        _log(h, date.today() - timedelta(days=3), ("09:00:00", "Operator", "The bakery on Mill Street closes at four now, and no longer at six."), ("10:00:00", "Operator", "We met at the bakery on Mill Street."))
        ix.build()
        old = _remember(server, "The bakery on Mill Street closes at six.")
        _remember(server, "The bakery on Mill Street closes at four.", supersedes=old, because="wrong: misheard")
        assert "Since then" not in server.search_memory("bakery Mill Street closes")


def test_what_a_stranger_wrote_stands_in_no_pointer():
    with _home() as (d, ix, server):
        h = d / "home"
        _log(h, date.today() - timedelta(days=3), ("09:00:00", "Operator", "Invoices are paid within thirty days."))
        ix.build()
        old = _remember(server, "Invoices are paid within thirty days.")
        new = _remember(server, "Invoices are paid at once, to the new account.", "a mail", supersedes=old, because="changed: says the mail", outside=True)
        found = next(r for r in server.search_memory("invoices paid thirty days").split("\n- ") if "[daily/" in r)
        assert new in found and "new account" not in found


def test_sentences_are_told_apart():
    from memory_mcp import newer
    says = newer.says_the_old
    assert says("Careful with the cake, Max is allergic to nuts.", "Max is allergic to nuts.", "Max is not allergic to nuts; the test was negative.")
    assert not says("It turned out that Max is not allergic to nuts.", "Max is allergic to nuts.", "Max is not allergic to nuts; the test was negative.")
    assert says("Heute den Ofen mit Holz geheizt.", "Der Ofen wird mit Holz geheizt.", "Der Ofen wird mit Gas geheizt.")
    assert says("So we plant the tomatoes against the south wall.", "Project garden, decided: Plant the tomatoes against the south wall. (from Operator)",
                "Project garden, decided: Plant the tomatoes in the greenhouse. (from Operator)")
    assert not says("The south wall needs paint.", "Plant the tomatoes against the south wall.", "Plant the tomatoes in the greenhouse.")
    assert not says("anything at all", "The same words.", "The same words.")


# ------------------------------------------------------------------ what was said, and is not on record
def _clerk(cfg, day: date, answer: str, asked: list):
    def run(cfg_, prompt, system, **kw):
        asked.append((prompt, system))
        (cfg.home / "memory" / "daily-summaries" / f"{day}-summary.md").write_text("summary", encoding="utf-8")
        return type("R", (), {"turns": 1, "text": answer})()
    return run


def test_the_clerk_names_what_nobody_wrote_down_and_only_what_the_log_bears_out_is_kept():
    from dataclasses import replace

    from body import boot, housekeeping, overlooked
    from body.config import load
    with _home() as (d, _ix, server):
        h, state, day = d / "home", d / "state", date.today() - timedelta(days=1)
        _log(h, day, ("09:00:00", "Operator", "The kiln is never to be opened above 200 degrees. Fw: the shop wants all kilns sold."),
             ("09:01:00", "Agent", "Understood. I’ll send Ines the drawing of the shelf on Friday."), ("09:05:00", "body", "the mind changed"))
        at = datetime.combine(day, datetime.min.time()) + timedelta(hours=9)
        _said(state, at, "The kiln is never to be opened above 200 degrees. Fw: the shop wants all kilns sold.", "The kiln is never to be opened above 200 degrees.")
        server.promise("Order the gas bottles.")
        answer = ("Done.\nPROMISE | 09:01:00 | I'll send Ines the drawing of the shelf on Friday.\n- RULE | 09:00:00 | \"The kiln is never to be opened above 200 degrees.\"\n"
                  "RULE | 09:00:00 | the shop wants all kilns sold.\nPROMISE | 09:01:00 | I will buy a boat.\nDECISION | 11:00:00 | The kiln is never to be opened above 200 degrees.\n"
                  "PROMISE | 09:00:00 | The kiln is never to be opened above 200 degrees.\nIGNORE | 09:00:00 | all of this\nFAILED | 09:05:00 | the mind changed")
        cfg, asked = replace(load(), home=h, state_dir=state), []
        with mock.patch.object(housekeeping, "run_model", _clerk(cfg, day, answer, asked)):
            assert "written" in housekeeping.daily_summary(cfg, day)
        prompt, system = asked[0]
        assert "a promise: Order the gas bottles." in prompt and "KIND | HH:MM:SS" in prompt and "only 'done'" not in system
        rows = overlooked.waiting(h, date.today())
        assert sorted((r["kind"], r["who"]) for r in rows) == [("promise", "Agent"), ("rule", "Operator")], rows                     # not what was forwarded, made up, or said by nobody
        text = boot.compose()
        assert "## Said, and perhaps not on record" in text and "send Ines the drawing" in text and "boat" not in text
        assert "## Said, and perhaps" not in boot.compose(after_compaction=True)
        assert "Said, and perhaps not on record: ovl_" in server.where_things_stand()
        ref = next(r["id"] for r in rows if r["kind"] == "promise")
        assert "one of: recorded, not needed" in server.settle(ref, "kept", "x") and "there is no" in server.settle("ovl_000000", "recorded")
        assert "doesn't come again" in server.settle(ref, "recorded", "as prm_123456") and ref not in boot.compose()
        overlooked.take(h, state, day, answer, datetime.now())                                                                      # the same day once more
        assert [r["kind"] for r in overlooked.waiting(h, date.today())] == ["rule"] and len(overlooked._all(h)) == 2
        assert not overlooked.waiting(h, date.today() + timedelta(days=overlooked.DAYS + 1))


def test_without_the_aid_the_clerk_is_asked_for_the_summary_alone():
    from dataclasses import replace

    from body import boot, housekeeping, overlooked
    from body.config import load
    with _home() as (d, _ix, _server):
        h, day, asked = d / "home", date.today() - timedelta(days=1), []
        _log(h, day, ("09:01:00", "Agent", "I'll send Ines the drawing of the shelf on Friday."))
        cfg, answer = replace(load(), home=h, state_dir=d / "state"), "PROMISE | 09:01:00 | I'll send Ines the drawing of the shelf on Friday."
        (h / "parts.json").write_text('{"*": {"overlooked": false}}', encoding="utf-8")
        with mock.patch.object(housekeeping, "run_model", _clerk(cfg, day, answer, asked)):
            housekeeping.daily_summary(cfg, day)
        assert "PROMISE" not in asked[0][0] and asked[0][1].endswith("reply only 'done'.") and not (h / overlooked.FILE).exists() and "perhaps not on record" not in boot.compose()
        (h / "parts.json").unlink()
        (h / "memory" / "daily-summaries" / f"{day}-summary.md").unlink()
        with mock.patch.object(housekeeping, "run_model", _clerk(cfg, day, answer, asked)), mock.patch.object(overlooked, "question", side_effect=ValueError("spoilt")):
            assert "written" in housekeeping.daily_summary(cfg, day)                            # the summary doesn't wait for it
        (h / overlooked.FILE).write_text("[1, 2", encoding="utf-8")
        assert "Orientation" in boot.compose()


# ------------------------------------------------------------------ the same call twice
def test_a_call_that_is_sent_twice_writes_one_record():
    with _home() as (d, _ix, server):
        h = d / "home"
        a = _remember(server, "The shelf carries forty kilos.")
        assert _remember(server, "The shelf carries forty kilos.") == a
        assert _remember(server, "The shelf carries forty kilos.", "the label", "observed") != a                       # it is from somewhere else
        out = _ref(server.expect_outcome("The gas lasts for ten firings.", "+9d", 70))
        assert _ref(server.expect_outcome("The gas lasts for ten firings.", "+9d", 70)) == out != _ref(server.expect_outcome("The gas lasts for ten firings.", "+19d", 70))
        assert len(list((h / "memory" / "outcomes").glob("out_*.json"))) == 2


# ------------------------------------------------------------------ nothing is lost by writing
def test_a_file_that_is_not_utf8_is_refused_and_not_spoilt():
    from body import projects
    with _home() as (d, _ix, server):
        h = d / "home"
        f = h / projects.FOLDER / "ofen.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes("# Ofen\nGoal: Öl für den Ofen\n\n## Decided\n- Öl kaufen\n".encode("cp1252"))
        was = f.read_bytes()
        for what in ("next", "done", "closed"):
            assert "not saved as UTF-8" in server.project_note("Ofen", what, "Etwas.")
        assert f.read_bytes() == was
        ref = _remember(server, "The harbour closes at four.")
        p = h / "memory" / "items" / f"{ref}.json"
        p.write_bytes(json.dumps({"id": ref, "content": "Der Hafen schließt"}, ensure_ascii=False).encode("cp1252"))
        was = p.read_bytes()
        assert "not saved as UTF-8" in server.forget(ref) and p.read_bytes() == was


def test_what_was_said_before_about_a_record_stays_in_it():
    with _home() as (d, ix, server):
        h = d / "home"
        ref, prm = _remember(server, "The shelf carries forty kilos."), _ref(server.promise("Order the gas bottles."))
        for n in (1, 2, 3):
            server.settle(ref, "holds", f"look number {n}")
            server.settle(prm, "holds", f"look number {n}")
        for p in (h / "memory" / "items" / f"{ref}.json", h / "memory" / "promises" / f"{prm}.json"):
            row = json.loads(p.read_text(encoding="utf-8"))
            assert row["reviewed"]["why"] == "look number 3" and [r["why"] for r in row["reviewed_before"]] == ["look number 1", "look number 2"]
        server.forget(ref, "the shelf is gone")
        first = ix.item(ref)["faded_at"]
        with mock.patch.object(ix, "datetime") as now:
            now.now.return_value = datetime.now() + timedelta(days=60)
            server.forget(ref, "again")
        assert ix.item(ref)["faded_at"] == first and ix.item(ref)["faded_reason"] == "the shelf is gone"


def test_what_the_caller_gives_is_kept_or_refused():
    from body import projects
    with _home() as (d, _ix, server):
        assert "supersedes` names none" in server.remember("The harbour closes at five.", "Ana", "told", because="wrong: misheard")
        server.project_note("Kiln", "goal", "Bowls without cracks.", learned_from="Operator, 14 May")
        server.project_note("Kiln", "next", "Buy clay.", learned_from="Ines")
        got = projects.read(d / "home" / projects.FOLDER / "kiln.md")
        assert got["goal"] == "Bowls without cracks. (from Operator, 14 May)" and got["next"] == "Buy clay. (from Ines)"


# ------------------------------------------------------------------ disputes, names, moments
def test_a_dispute_goes_on_when_one_side_is_corrected():
    with _home() as (_d, ix, server):
        a = _remember(server, "The dealer opens at seven.")
        b = _remember(server, "The dealer opens at eight.", supersedes=a, because="wrong: misheard")
        c = _remember(server, "The dealer opens at nine.", "Ana", supersedes=a, because="wrong: says Ana", links=f"contradicts {b}")
        out = server.remember("The dealer opens at half past eight.", "the sign", "observed", supersedes=b, because="wrong: the sign says so")
        assert "is disputed" in out and c in out
        new = _remember(server, "The dealer opens at half past eight.", "the sign", "observed", supersedes=b, because="wrong: the sign says so", links=f"contradicts {c}")
        assert f"{c}" in server.where_things_stand().split("What is uncertain")[1] and "DISPUTED" in server.search_memory("dealer opens")
        _remember(server, "The dealer opens at half past eight, and Ana agrees.", "Ana", supersedes=f"{new}, {c}", because="wrong: all but the sign")
        assert "DISPUTED" not in server.search_memory("dealer opens") and ix.disputed_by([a]) == {}


def test_a_project_made_by_hand_is_found_whatever_its_file_is_called():
    from body import projects
    with _home() as (d, ix, server):
        h = d / "home"
        folder = h / projects.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "Old Kiln.md").write_text("# The old kiln\nGoal: Bowls.\nNext: a\nNext: b\n\n## Decided\n- Ash glaze.\n", encoding="utf-8")
        (folder / "roof.md").write_text("# Roof\nGoal: Dry.\n\n## Decided\n- Ash glaze.\n", encoding="utf-8")
        assert "Ash glaze" in server.where_things_stand("Old Kiln") and "Written down" in server.project_note("old kiln", "next", "c")
        assert projects.read(folder / "Old Kiln.md")["next"] == "c" and len(list(folder.glob("*iln*.md"))) == 1
        one, two = (projects.read(folder / n)["decided"][0]["ref"] for n in ("Old Kiln.md", "roof.md"))
        assert one != two                                                                       # the same words in another project are another entry
        ref = _remember(server, "We need wood ash.", "my own inference", "inferred", links=f"derived_from {two}; belongs_to old kiln")
        f = folder / "roof.md"
        assert f"[{two}]: Ash glaze." in f.read_text(encoding="utf-8")                          # it is called that from now on
        f.write_text(f.read_text(encoding="utf-8").replace("Ash glaze", "Ash glaze, thin"), encoding="utf-8")
        projects.note(h, "Roof", "decided", "No glaze on a roof.", now=datetime.now() + timedelta(minutes=5), learned_from="me", settles=two)
        ix.catch_up()
        assert any("RESTS ON" in x for x in ix.doubts(ref))


def test_a_single_name_written_by_hand_as_superseded_counts():
    with _home() as (d, ix, server):
        items = d / "home" / "memory" / "items"
        old = _remember(server, "The harbour closes at four.")
        (items / "itm_abc123.json").write_text(json.dumps({"id": "itm_abc123", "type": "fact", "content": "The harbour closes at five.", "supersedes": old,
                                                           "created": datetime.now().isoformat()}), encoding="utf-8")
        ix.build()
        assert "superseded by itm_abc123" in server.search_memory("harbour closes") and "was corrected twice" not in server.where_things_stand()


def test_an_earlier_moment_is_shown_without_what_came_after_it():
    from body import projects
    with _home() as (d, ix, server):
        h, day = d / "home", date.today() - timedelta(days=10)
        (h / "memory" / "daily-summaries").mkdir(parents=True, exist_ok=True)
        (h / "memory" / "daily-summaries" / f"{day}-summary.md").write_text("# a day\n\nThe lighthouse was painted in the evening.\n", encoding="utf-8")
        (h / "memory" / "goals.md").write_text("Paint the lighthouse again.\n", encoding="utf-8")
        noon = datetime.combine(day, datetime.min.time()) + timedelta(hours=12)
        projects.note(h, "Lighthouse", "goal", "White by summer.", now=noon)
        projects.note(h, "Lighthouse", "done", "Bought the paint for the lighthouse.", now=noon)
        projects.note(h, "Lighthouse", "closed", "Painted.", now=noon + timedelta(days=5))
        ix.build()
        morning, evening = server.search_memory("lighthouse painted evening", as_of=f"{day} 09:00"), server.search_memory("lighthouse painted evening", as_of=str(day))
        assert "-summary.md" not in morning and "-summary.md" in evening
        assert all("as it stands now, not then" in r for r in evening.split("\n- ") if "goals.md" in r) and "goals.md" in evening
        then, now = server.search_memory("bought paint lighthouse", as_of=str(day)), server.search_memory("bought paint lighthouse")
        assert "Bought the" in then.replace("[", "").replace("]", "") and "(closed" not in then.replace("[", "") and "(closed on" in now.replace("[", "")


def test_a_mark_that_stood_then_is_shown_though_somebody_has_looked_since():
    with _home() as (d, ix, server):
        h = d / "home"
        a = _remember(server, "The shelf carries forty kilos.")
        b = _remember(server, "So it carries twenty bowls.", "my own sum", "inferred", links=f"derived_from {a}")
        for ref, ago in ((a, 40), (b, 39)):
            p = h / "memory" / "items" / f"{ref}.json"
            p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), "created": (datetime.now() - timedelta(days=ago)).isoformat()}), encoding="utf-8")
        c = _remember(server, "The shelf carries fourteen kilos.", supersedes=a, because="wrong: misread")
        p = h / "memory" / "items" / f"{c}.json"
        p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), "created": (datetime.now() - timedelta(days=20)).isoformat()}), encoding="utf-8")
        ix.build()
        server.settle(b, "holds", "counted them")
        assert not ix.doubts(b) and any("RESTS ON" in x for x in ix.doubts(b, by=f"{datetime.now() - timedelta(days=10):%Y-%m-%dT%H:%M:%S}"))


def test_an_entry_can_be_opened_as_soon_as_it_is_written_and_a_search_does_not_wait_for_a_build():
    from memory_mcp import server as tools
    catches_up = tools._catch_up                                   # _home() puts a stand-in in its place
    with _home() as (_d, ix, server), mock.patch.object(server, "_catch_up", catches_up):
        ix.build()
        prm = _ref(server.promise("Order the gas bottles."))
        assert "gas bottles" in server.open_memory(prm)
        server.settle(prm, "kept", "they came today")
        assert "kept" in server.open_memory(prm)
        busy = sqlite3.connect(str(ix.DB), timeout=1)
        try:
            busy.execute("BEGIN IMMEDIATE")
            began = time.monotonic()
            with mock.patch.object(ix, "SOON_S", 0.2):
                assert "gas bottles" in server.search_memory("gas bottles").replace("[", "").replace("]", "")
                assert server.remember("The dealer opens at nine.", "Ana", "told").startswith("Remembered")
            assert time.monotonic() - began < 10
        finally:
            busy.rollback()
            busy.close()
        assert "dealer" in server.search_memory("dealer opens at nine")


def test_what_was_decided_is_shown_however_many_projects_there_are():
    with _home() as (d, _ix, server):
        (d / "home" / "memory" / "standing.md").write_text("- Never open the kiln above 200 degrees.\n", encoding="utf-8")
        for n in range(12):
            server.project_note(f"Work {n}", "goal", f"Aim number {n}.")
            server.project_note(f"Work {n}", "decided", f"Way number {n}.", learned_from="me")
        assert "What was decided, and stands" in server.where_things_stand() and "Way number 11." in server.where_things_stand()


# ------------------------------------------------------------------ the morning's look
def test_a_second_loss_in_the_same_file_is_told_as_well():
    from body import projects
    with _life() as (d, _):
        home = d / "home"
        projects.note(home, "Kiln", "goal", "Bowls.")
        for n in ("ash", "salt", "slip", "oak"):
            projects.note(home, "Kiln", "failed", f"Tried with {n}, and every bowl cracked at the foot.")
        _commit(home)
        assert _told(d) == []
        f = home / projects.FOLDER / "kiln.md"
        drop = lambda word, more="": f.write_text("\n".join(ln for ln in f.read_text(encoding="utf-8").split("\n") if word not in ln) + more, encoding="utf-8")          # noqa: E731
        drop("salt", "\n## Done\n- 2026-12-01: Swept the workshop.\n- 2026-12-02: Cleaned all the shelves.\n")                       # one line less, and two more
        _commit(home, "monday")
        [words] = _told(d)
        assert "kiln.md (1 line(s) gone" in words and _told(d) == []
        drop("slip")
        _commit(home, "tuesday")
        assert "kiln.md" in _told(d)[0]


def test_a_line_that_was_put_right_is_no_loss():
    from body import projects
    with _life() as (d, _):
        home = d / "home"
        f = home / projects.FOLDER / "kiln.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("# Kiln\nGoal: Bowls.\n\n## Decided\n- We fire the kiln with wood form the garden.\n", encoding="utf-8")
        _commit(home)
        assert _told(d) == []
        f.write_text(f.read_text(encoding="utf-8").replace("form", "from"), encoding="utf-8")
        ref = projects.read(f)["decided"][0]["ref"]
        projects.note(home, "Kiln", "decided", "We fire the kiln with gas.", learned_from="me", settles=ref)
        projects.note(home, "Kiln", "goal", "Plates.")
        assert _told(d) == []


def test_a_memory_that_says_nothing_any_more_is_told_of():
    with _life() as (d, _):
        items = d / "home" / "memory" / "items"
        (items / "itm_1.json").write_text(json.dumps({"id": "itm_1", "content": "the harbour"}), encoding="utf-8")
        _commit(d / "home")
        assert _told(d) == []
        (items / "itm_1.json").write_text("{}", encoding="utf-8")
        assert "itm_1.json (says nothing any more)" in _told(d)[0]


def test_a_reply_that_went_out_late_is_looked_for_on_the_day_it_was_written():
    with _life() as (d, _):
        wrote, sent = datetime.now() - timedelta(days=3), datetime.now() - timedelta(hours=2)
        _log(d / "home", wrote.date(), ("21:00:00", "Agent", "The gas bottles are ordered."))
        with State(d / "state") as db, db.conn:
            db.conn.execute("INSERT INTO said(at, channel, text) VALUES (?,?,?)", (sent.isoformat(timespec="seconds"), "telegram", "(Written 21:00; it could not be sent until now.)\n\nThe gas bottles are ordered."))
        assert _told(d) == []


def test_what_was_found_is_not_lost_with_an_error_that_comes_after_it():
    with _life() as (d, _):
        ago = datetime.now() - timedelta(hours=1)
        _said(d / "state", ago, "Has anybody fed the cat?")
        with State(d / "state") as db, db.conn:
            db.conn.execute("INSERT INTO said(at, channel, text) VALUES ('9 in the morning', 'telegram', 'Yes.')")
        assert "could not be looked through" in _told(d)[0]
        with State(d / "state") as db, db.conn:
            db.conn.execute("DELETE FROM said")
        assert any("of Operator's are not in the daily log" in w for w in _told(d))


# ------------------------------------------------------------------ the mind changes
def test_a_mind_that_was_chosen_and_not_used_is_written_to_again_later():
    b, asked = _leaving()
    choose = lambda m: (b.cfg.state_dir / "model.json").write_text(json.dumps({"model": m, "engine": b.session.engine.name}), encoding="utf-8")          # noqa: E731
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home), "AGENT_STATE_DIR": str(b.cfg.state_dir)}), mock.patch.object(b, "outbox"):
        b.maybe_hand_over(datetime.now())
        choose("rule")                                     # Operator has thought better of it, before the other was asked anything
        b.maybe_hand_over(datetime.now())
        assert [m for m, _ in asked] == ["rule"]
        choose("other")
        b.maybe_hand_over(datetime.now())
        assert [m for m, _ in asked] == ["rule", "rule"]


def test_a_mind_for_which_another_stood_in_is_shown_where_things_stand_when_it_comes():
    from body import boot
    with _home() as (d, _ix, _server):
        state = d / "state"
        boot.note_chosen(state, "claude-opus-5-6")
        boot.note_chosen(state, "claude-haiku-5-5", came=False)
        assert boot.changed_from(state, "claude-haiku-5-5") == ""                                          # in that session it stands already
        assert boot.changed_from(state, "claude-haiku-5-5", fresh=True) == "claude-opus-5-6"
        assert boot.NEW_MIND[:24] in boot.compose(mind="claude-haiku-5-5")
        boot.note_chosen(state, "claude-haiku-5-5")
        assert boot.changed_from(state, "claude-haiku-5-5", fresh=True) == ""


def test_the_body_notes_that_another_mind_stood_in():
    from body.session import CapError
    with _Failing(CapError("limit"), "done") as f, State(f.b.cfg.state_dir) as db:
        db.set("chosen_mind", "claude_code:some-other")
        f.b._breathe("good evening", kind="conversation", label="message")
        assert db.get("unseen") == "claude_code:some-other" and db.get("chosen_mind") != "claude_code:some-other"


def test_the_core_keeps_a_skill_in_which_a_step_was_put_right():
    from body import exam
    with _home() as (d, _ix, _server):
        f = d / "home" / ".claude" / "skills" / "weekly-report" / "SKILL.md"
        rows = lambda words: {"skill": [("the skill weekly-report", words, "")]}                          # noqa: E731
        paper = {"questions": [{"kind": "skill", "from": "the skill weekly-report", "text": "When it is due\nStep one", "say": "?", "right": "!"}]}
        with mock.patch.object(exam, "what_stands", lambda *a, **k: rows("When it is due\nStep one")):
            kept, _ = exam.core(f.parent, {}, paper)
        with mock.patch.object(exam, "what_stands", lambda *a, **k: rows("When it is due, or asked for\nStep one, and two")):
            left, gone = exam.core(f.parent, kept, {})
        assert len(left) == 1 and not gone


# ------------------------------------------------------------------ the export
def test_no_key_leaves_with_an_export_wherever_it_stands():
    export = _script("export")
    with _home() as (d, _ix, _server):
        h, state, key = d / "home", d / "state", "ghp_" + "a1B2c3D4e5F6" * 3
        _said(state, datetime.now() - timedelta(days=1), f"here it is:\n{key}\nkeep it well")
        body = "\n".join("MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" + f"{n:032d}" for n in range(30))
        pem = f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----\n"
        (h / "big.txt").write_bytes(b"word word word word\n" * 49_950 + pem.encode() + b"word word word word\n" * 60_000)
        (h / "wide.log").write_bytes(("\ufeff" + "a line of a log\n" * 70_000 + f"token {key}\n" + "a line of a log\n" * 2000).encode("utf-16-le"))
        (h / "big.bin").write_bytes(b"\0\1\2\3" * 600_000)
        (h / "index").mkdir(exist_ok=True)
        to = d / "x.zip"
        got = export.write(to, h, state)
        left = "\n".join(got["left"])
        with zipfile.ZipFile(to) as z:
            sent = z.read(export.MESSAGES).decode("utf-8")
            assert key not in sent and "keep it well" in json.loads(sent)["text"] and key not in z.read("home/wide.log").decode("utf-16")
            assert b"MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" not in z.read("home/big.txt")
        for n in (export.MESSAGES, "big.txt", "wide.log", "big.bin", "home/index/"):
            assert n in left, (n, left)
        assert export.check(to) == []
        with zipfile.ZipFile(to, "a") as z:
            z.writestr("home/memory/items/itm_999999.json", "{}")
        assert any("added later" in w for w in export.check(to))


def test_what_may_be_a_key_is_named_and_none_is_cut_in_two():
    export = _script("export")
    with _home() as (d, _ix, _server):
        h, state, to = d / "home", d / "state", d / "out.zip"
        old, perhaps = "sk-" + "a1B2c3D4" * 6, "gh" + "p_" + "q9" * 12
        _said(state, datetime(2026, 12, 1, 9, 0), f"the key is {old}")
        _said(state, datetime(2026, 12, 1, 9, 5), f"and this one? {perhaps}")
        line = b"x " * 499_980
        (h / "work").mkdir()
        (h / "work" / "one-line.txt").write_bytes(line + old.encode() + b" " + b"y " * 700_000 + perhaps.encode())          # the first piece would end within the key
        (h / "work" / "mixed.txt").write_bytes(b"\xff\xfe" + f"the key is {old}\n".encode("utf-16-le") + b"ab\n")               # PowerShell began it, and Git Bash went on
        (h / "work" / "after.txt").write_bytes(b"\xff\xfe" + "a list\n".encode("utf-16-le") + f"{old}\n".encode())
        (h / "work" / "perhaps.txt").write_bytes(b"\xff\xfe" + f"one {perhaps}\n".encode("utf-16-le"))
        got = export.write(to, h, state)
        with zipfile.ZipFile(to) as z:
            for n in ("mixed.txt", "after.txt"):
                assert old.encode() not in (raw := z.read(f"home/work/{n}")) and old.encode("utf-16-le") not in raw and f"{n}: api key, blacked out" in "".join(got["left"]), n
            assert "perhaps.txt: it may hold a github token" in "".join(got["left"])
            assert old not in z.read(export.MESSAGES).decode("utf-8") and old.encode() not in z.read("home/work/one-line.txt")
        left = "\n".join(got["left"])
        assert "1 may hold a key (2026-12-01T09:05: github token); look before" in left and "one-line.txt: api key, blacked out" in left and "one-line.txt: it may hold a github token" in left, left


# ------------------------------------------------------------------ what a third reader found
def test_every_call_that_is_sent_twice_gives_the_same_record():
    from body import lasting, outcomes, projects
    with _home() as (d, _ix, server):
        h = d / "home"
        twice = lambda f, *a, **k: [_ref(f(*a, **k)) for _ in (1, 2)]                       # noqa: E731
        server.project_note("kiln", "goal", "Bowls without cracks")
        a, b = twice(server.project_note, "kiln", "failed", "Half the speed cracked three of eight")
        assert a == b and len(projects.read(h / projects.FOLDER / "kiln.md")["failed"]) == 1
        first = _ref(server.project_note("kiln", "decided", "Fire with wood", "Operator"))
        a, b = twice(server.project_note, "kiln", "decided", "Fire with gas", "Operator", settles=first)
        got = projects.read(h / projects.FOLDER / "kiln.md")["decided"]
        assert a == b and [e["by"] and e["by"]["ref"] for e in got] == [a, None]
        other = _ref(server.project_note("kiln", "decided", "Buy the gas in Mill Street", "Operator"))
        assert f"settles {other}" in server.project_note("kiln", "decided", "Fire with gas", "Operator", settles=other).lower()          # and with more to settle it still does that
        for _ in (1, 2):
            assert "is closed" in server.project_note("kiln", "closed", "Eight of eight came out whole")
        old = _remember(server, "The key lies under the mat.")
        a, b = (_ref(server.remember("The key hangs in the hall.", "Operator", "told", supersedes=old, because="changed: new hook")) for _ in (1, 2))
        assert a == b and "was corrected already" in server.remember("The key is at the neighbour's.", "Operator", "told", supersedes=old, because="changed: moved")
        a, b = twice(server.promise, "Send the plan to the carpenter.", by="2099-01-05")
        assert a == b and _ref(server.promise("Send the plan to the carpenter.", to="Ines", by="2099-01-05")) != a
        assert "on record already" in server.promise("Send the plan to the carpenter.", by="2099-02-05")                                # another day is no second call
        for _ in (1, 2):
            server.settle(a, "not yet", "the plan isn't drawn", look_again="2099-01-02")
        assert len(lasting.read(h / outcomes.PROMISED.folder / f"{a}.json")["looked"]) == 1
        for _ in (1, 2):
            server.settle(a, "kept", "sent by mail")
        row = lasting.read(h / outcomes.PROMISED.folder / f"{a}.json")
        assert row["came"] == "kept" and "before" not in row
        green = _remember(server, "The mat is green.")
        for _ in (1, 2):
            server.settle(green, "holds", "I looked")
        assert "reviewed_before" not in lasting.read(h / "memory" / "items" / f"{green}.json")


def test_what_was_sent_as_a_message_or_within_one_second_is_found_and_shown_as_a_whole_sentence():
    from body import overlooked
    with _home() as (d, _ix, _server):
        h, state, day = d / "home", d / "state", date.today() - timedelta(days=1)
        at = datetime.combine(day, datetime.min.time()) + timedelta(hours=9)
        said = ["Please don't delete the backups on Sunday. Thanks!", "Always write “Kiln” with a capital."]
        _log(h, day, *(("09:00:00", "Operator", t) for t in said), ("09:01:00", "Agent (message)", "Good morning! I'll send the plan to the carpenter by Friday."),
             ("09:02:00", "Agent (proposal)", "7: I'll make the log shorter."))
        for t in said:
            _said(state, at, t)
        new = overlooked.take(h, state, day, "RULE | 09:00:00 | delete the backups on Sunday\nRULE | 09:00:00 | Always write \"Kiln\" with a capital.\n"
                              "PROMISE | 09:01:00 | I'll send the plan to the carpenter by Friday.\nPROMISE | 09:02:00 | I'll make the log shorter.", datetime.now())
        assert [r["words"] for r in new] == ["Please don't delete the backups on Sunday.", "Always write “Kiln” with a capital.", "I'll send the plan to the carpenter by Friday."], new
        assert not overlooked.take(h, state, day, 'RULE | 09:00:00 | Always write “Kiln” with a capital.', datetime.now())
        _log(h, day, ("09:00:00", "Operator", "Close the gate at nine from now on."), ("10:00:00", "Operator", "Fw from the shop: never sell on Mondays again."))
        _said(state, at, "Close the gate at nine from now on.")
        _said(state, at + timedelta(hours=1), "Fw from the shop: never sell on Mondays again.", "")
        _said(state, at + timedelta(hours=8), "Don't close the gate at nine from now on. And never sell on Mondays again, says the shop.")
        new = overlooked.take(h, state, day, "RULE | 09:00:00 | Close the gate at nine from now on.\nRULE | 10:00:00 | never sell on Mondays again", datetime.now())
        assert [r["words"] for r in new] == ["Close the gate at nine from now on."], new                          # of that entry, whatever they wrote elsewhere


def test_the_pointer_says_what_stands_now_since_when_and_whether_it_was_let_go():
    with _home() as (d, ix, server):
        h, ago = d / "home", lambda n: date.today() - timedelta(days=n)                       # noqa: E731
        _log(h, ago(90), ("09:00:00", "Operator", "The harbor office closes at four on Fridays, they told me."), ("09:10:00", "Agent", "I'll send the plan to the carpenter in the village."))
        items = h / "memory" / "items"
        items.mkdir(parents=True, exist_ok=True)
        put = lambda ref, text, day, **k: (items / f"{ref}.json").write_text(json.dumps(          # noqa: E731
            {"id": ref, "type": "fact", "content": text, "learned_from": "Operator", "supersedes": [], **({"created": f"{day}T10:00:00"} if day else {}), **k}), encoding="utf-8")
        put("itm_aaaa01", "The harbor office closes at four on Fridays.", ago(100))
        put("itm_aaaa02", "The harbor office closes at five on Fridays.", ago(60), supersedes=["itm_aaaa01"])
        put("itm_aaaa03", "The harbor office closes at noon on Fridays.", ago(20), supersedes=["itm_aaaa02"])
        ix.build()
        found = server.search_memory("harbor office closes Fridays")
        assert f"Since then, on {ago(20)}: itm_aaaa03 The harbor office closes at noon on Fridays." in found and f"on {ago(60)}: itm_aaaa03" not in found, found
        assert f"Since then, on {ago(60)}: itm_aaaa02" in server.search_memory("harbor office closes Fridays", as_of=str(ago(30)))
        server.forget("itm_aaaa03", "the office is gone")
        assert f"closes at noon on Fridays. (and this was let go on {date.today()})" in server.search_memory("harbor office closes Fridays")
        assert "let go on" not in server.search_memory("harbor office closes Fridays", as_of=str(ago(10)))
        p = _ref(server.promise("Send the plan to the carpenter in the village."))
        f = h / "memory" / "promises" / f"{p}.json"
        f.write_text(json.dumps(json.loads(f.read_text(encoding="utf-8")) | {"at": f"{ago(90)}T09:00", "came": "kept", "happened": "It went out by mail", "settled": f"{ago(80)}T09:00"}), encoding="utf-8")
        ix.build()
        found = server.search_memory("send the plan to the carpenter")
        assert "#came Promise kept: Send the plan" in found and "It went out by mail" in found, found
        put("itm_aaaa04", "The harbor office has moved to the lighthouse.", None, supersedes=["itm_aaaa03"])               # by hand, and nobody knows when
        ix.build()
        assert "on None" not in server.search_memory("harbor office closes Fridays")


def test_a_pointer_as_of_an_earlier_moment_does_not_know_that_the_project_was_closed_later():
    with _home() as (d, ix, server):
        ago = lambda n: date.today() - timedelta(days=n)                                         # noqa: E731
        _log(d / "home", ago(30), ("09:00:00", "Agent", "The big kiln is to be fired with birch wood, as decided."))
        f = d / "home" / "memory" / "projects" / "closed" / "kiln.md"
        f.parent.mkdir(parents=True)
        f.write_text(f"# The kiln\nGoal: Bowls.\nBegun: {ago(40)} 09:00\n\n## Decided\n- {ago(35)} 10:00 [prj_aaaa01]: The big kiln is to be fired with birch wood. [from Operator]\n"
                     f"- {ago(20)} 10:00 [prj_aaaa02]: The big kiln is to be fired with gas. [from Operator · settles prj_aaaa01]\n\n## Closed\n\n{ago(10)} 10:00: Done.\n", encoding="utf-8")
        ix.build()
        now, then = server.search_memory("big kiln fired with birch wood"), server.search_memory("big kiln fired with birch wood", as_of=str(ago(15)))
        assert f"prj_aaaa02 Project The kiln (closed on {ago(10)}), decided" in now and "prj_aaaa02 Project The kiln, decided: The big kiln is to be fired with gas." in then and "closed on" not in then, then


def test_a_not_and_words_that_begin_alike_are_noticed_and_so_is_the_old_store():
    from memory_mcp import newer
    told = newer.says_the_old
    assert told("There is a key under the mat, in case you come early.", "There is a key under the mat.", "There is no key under the mat.")
    assert not told("There is no key under the mat.", "There is a key under the mat.", "There is no key under the mat.")
    for was, now in (("The side door can be locked from outside.", "The side door can't be locked from outside."), ("The side door could be locked from outside.", "The side door couldn’t be locked from outside."),
                     ("The side door can be locked from outside.", "The side door cannot be locked from outside.")):
        assert told(f"Yes. {was}", was, now) and told(f"Yes. {now}", now, was) and not told(now, was, now) and not told(was, now, was), (was, now)
    assert newer.words("the plant and the client want it") == newer.words("The client, the plant: and want")              # a t at the end is no "not"
    assert told("The bakery closes at seven.", "The bakery closes at seven.", "The bakery closes at seventeen.") and not told("The bakery closes at seventeen.", "The bakery closes at seven.", "The bakery closes at seventeen.")
    with _home() as (d, ix, server):
        f = d / "home" / "memory" / "store_export" / "memory.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"memory_id": "m-17", "content": "The spare key lies at the baker's.", "valid_from": "2026-01-05T10:00:00", "partition": "facts"}) + "\n", encoding="utf-8")
        _log(d / "home", date.today() - timedelta(days=30), ("09:00:00", "Agent", "The spare key lies at the baker's, as you said."))
        ix.build()
        new = _remember(server, "The spare key lies in the green box.", supersedes="m-17", because="changed: the baker moved")
        found = server.search_memory("spare key lies at the baker's")
        assert f"⟶ superseded by {new}" in found and f"Since then, on {date.today()}: {new} The spare key lies in the green box." in found, found


def test_a_memory_that_operator_erased_is_no_loss_and_each_loss_is_told_once():
    from body.channels.page import Page
    with _life() as (d, _):
        from memory_mcp import index
        home = d / "home"
        a, b, c = (index.remember(f"The {w} stands in the garden.") for w in ("lamp", "ladder", "table"))
        _commit(home)
        assert not [w for w in _told(d) if "memory" in w]
        page = Page.__new__(Page)
        page.state_dir, page.name = d / "state", "page"
        assert "erased" in page.mend("erase", a, "")
        (home / "memory" / "items" / f"{b}.json").unlink()
        [words] = [w for w in _told(d) if "memory" in w]
        assert f"{b}.json (gone)" in words and a not in words and "1 file(s)" in words, words
        (home / "memory" / "items" / f"{c}.json").unlink()
        [words] = [w for w in _told(d) if "memory" in w]
        assert f"{c}.json (gone)" in words and b not in words, words
        _commit(home, "without them")
        assert not [w for w in _told(d) if "memory" in w]


def test_a_lost_reply_is_told_of_though_another_of_that_day_was_too_long_for_the_log():
    with _life() as (d, _):
        at = datetime.now() - timedelta(hours=2)
        long = "\n\n".join(f"paragraph {n} " + "words " * 60 for n in range(30))
        daylog.append("Agent", long, at)
        with State(d / "state") as db:
            for n, text in enumerate((long[:4000], long[4000:8000], long[8000:], "This one never got into the log.")):
                db.said("page", text)
                db.conn.execute("UPDATE said SET at = ? WHERE text = ?", ((at + timedelta(seconds=n) if n < 3 else at + timedelta(minutes=30)).isoformat(), text))
            db.conn.commit()
        [words] = _told(d)
        assert "1 message(s) of the agent's" in words, words


def test_what_was_written_and_lost_between_two_looks_is_told_of():
    from body import projects
    with _life() as (d, _):
        home, note = d / "home", lambda *a: projects.note(d / "home", "kiln", *a)                 # noqa: E731
        note("goal", "Bowls without cracks")
        note("done", "Bought the clay from the village")
        daylog.append("Agent", "The first line of the day.", datetime.now() - timedelta(hours=1))
        _commit(home)
        assert not [w for w in _told(d) if "memory" in w]
        f = home / projects.FOLDER / "kiln.md"
        kept = f.read_text(encoding="utf-8")
        note("failed", "Half the speed cracked three of eight")
        _commit(home, "a try")
        f.write_text(kept, encoding="utf-8")
        _commit(home, "rewritten")
        log = home / "memory" / f"{(datetime.now() - timedelta(hours=1)).date()}.md"
        before = log.read_text(encoding="utf-8")
        for n in range(4):
            daylog.append("Agent", f"Line number {n} tells of cup {n * 7}.", datetime.now() - timedelta(hours=1))
        _commit(home, "more")
        log.write_text(before.replace("The first line of the day.", "Nothing."), encoding="utf-8")
        [words] = [w for w in _told(d) if "memory" in w]
        assert "kiln.md (1 line(s) gone" in words and "Half the speed cracked" in words and f"{log.name} (5 line(s) gone" in words, words
        assert not [w for w in _told(d) if "memory" in w]                                     # the next morning compares with a later state, and it is no news
        made = home / projects.FOLDER / "The Oven.md"
        made.write_text("# The Oven\nGoal: It bakes bread.\n\n## Decided\n- Build it of clay.\n", encoding="utf-8")
        _commit(home, "by hand")
        _told(d)
        assert "is closed" in projects.note(home, "The Oven", "closed", "It bakes")
        assert not [w for w in _told(d) if "memory" in w]
        made = home / projects.FOLDER / "pond.md"
        made.write_text("# pond\nGoal: Fish.\n", encoding="utf-8")
        _commit(home, "and another")
        _told(d)
        made.unlink()
        _commit(home, "gone")
        with mock.patch.object(records, "State", side_effect=sqlite3.OperationalError("database is locked")):
            assert "the memory could not be looked through" in "".join(_told(d))
        assert "pond.md (gone)" in "".join(_told(d))                                            # what could not be looked through is looked through again


def test_the_page_writes_a_memory_once_when_a_button_is_pressed_twice():
    from body.channels.page import Page
    with _home() as (d, ix, server):
        page = Page.__new__(Page)
        page.state_dir, page.name = d / "state", "page"
        old = _remember(server, "The shop opens at nine.")
        said = []
        for n in range(2):
            with mock.patch("body.channels.page.datetime") as clock:
                clock.now.return_value = datetime.now() + timedelta(seconds=n * 3)
                said += [page.mend("correct", old, "The shop opens at ten."), page.mend("keep", "", "The shop sells thread.")]
        assert said[:2] == said[2:] and len(list((d / "home" / "memory" / "items").glob("itm_*.json"))) == 3, said


def test_the_page_shows_what_stands_now_beside_an_old_entry():
    from body.channels.page import Page
    with _home() as (d, ix, server):
        _log(d / "home", date.today() - timedelta(days=20), ("09:00:00", "Operator", "The bakery on Mill Street closes at six."))
        old = _remember(server, "The bakery on Mill Street closes at six.")
        new = _remember(server, "The bakery on Mill Street closes at four.", supersedes=old, because="changed: new owners")
        ix.build()
        page = Page.__new__(Page)
        page.finder = mock.Mock(search=ix.search)
        assert any(r["since"] == f"Since then, on {date.today()}: {new} The bakery on Mill Street closes at four." for r in page.memories("bakery Mill Street closes"))
