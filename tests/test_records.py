"""That what is to be kept is kept: written so that a power cut leaves it whole, made up for when a night was missed, copied before its owner
deletes it, and missed when it is gone."""
from __future__ import annotations

import json
import os
import subprocess
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from here import RUNTIME, python
from test_memory import _home, _wrote
from test_parts import _quick, _raises, _script

from body import backup, daylog, housekeeping, overview, records, store, sync
from body.state import State

PHRASE = "correct horse battery"


@contextmanager
def _life(**more):
    """A home under git, a person's folder of its own in which Claude Code keeps its records, and a place for the copies."""
    with _home() as (d, ix, server):
        env = {"HOME": str(d / "me"), "USERPROFILE": str(d / "me"), "AGENT_ENGINE": "claude_code", "AGENT_BACKUP_TO": "", "AGENT_BACKUP_PASSPHRASE": PHRASE, **more}
        (d / "me").mkdir()
        with mock.patch.dict(os.environ, env), mock.patch.object(backup, "_key", _quick(backup)):
            from body.engines.claude_code import ClaudeCode
            folder = ClaudeCode.transcript_dir(d / "home")
            assert folder.is_relative_to(d / "me")
            folder.mkdir(parents=True)
            yield d, folder


def _session(folder: Path, name: str, *at: datetime, words: str = "I painted the lighthouse") -> Path:
    f = folder / f"{name}.jsonl"
    f.write_text("".join(json.dumps({"type": "assistant", "timestamp": t.astimezone().isoformat(), "message": {"content": [{"type": "text", "text": f"{words} {n}"}]}}) + "\n"
                         for n, t in enumerate(at)), encoding="utf-8")
    os.utime(f, (at[-1].timestamp(), at[-1].timestamp()))
    return f


def _noon(back: int) -> datetime:
    return datetime.combine(date.today() - timedelta(days=back), datetime.min.time()) + timedelta(hours=12)


def _commit(home: Path, words: str = "a day") -> None:
    if not (home / ".git").exists():
        sync._git(home, "init", "-q", "-b", "main")
    assert sync.commit(home, words) == ""


# ------------------------------------------------------------------ on the disk
def test_a_file_is_on_the_disk_before_it_takes_the_old_ones_place():
    with _home() as (d, _ix, _s):
        f, did = d / "a.json", []
        store.write_json(f, ["old"])
        sync_, replace = os.fsync, os.replace
        with mock.patch.object(store.os, "fsync", lambda n: did.append("disk") or sync_(n)), mock.patch.object(store.os, "replace", lambda a, b: did.append("place") or replace(a, b)):
            store.write_json(f, ["new"])
        assert did[:2] == ["disk", "place"] and json.loads(f.read_text(encoding="utf-8")) == ["new"]
        with mock.patch.object(store.os, "replace", side_effect=PermissionError("in use")), mock.patch.object(store, "PAUSE_S", 0):
            _raises(PermissionError, "in use", lambda: store.write_json(f, ["newer"]))
        assert json.loads(f.read_text(encoding="utf-8")) == ["new"] and [p.name for p in d.glob("a.json*")] == ["a.json"]
        did.clear()
        with mock.patch.object(store.os, "fsync", lambda n: did.append("disk")):
            daylog.append("Operator", "the harbour closes at four")
        assert did == ["disk"]
        with State(d / "state") as db:
            assert db.conn.execute("PRAGMA synchronous").fetchone()[0] == 2


# ------------------------------------------------------------------ the nights
def test_a_night_writes_every_day_that_has_no_record_yet():
    from memory_mcp import sessions
    with _life() as (d, folder):
        home = d / "home"
        _session(folder, "friday", _noon(4), _noon(4) + timedelta(hours=1))
        _session(folder, "over-two-days", _noon(3), _noon(2))
        _session(folder, "now", datetime.now())
        got = sessions.night(home)
        assert {p.stem for p in got} == {str(date.today() - timedelta(days=n)) for n in (4, 3, 2, 0)}, got
        assert "lighthouse 1" in (home / "memory" / "sessions" / f"{_noon(4).date()}.md").read_text(encoding="utf-8")
        assert {p.stem for p in sessions.night(home)} == {str(date.today())}                  # and the next night has only its own day to do


def test_a_record_written_before_its_day_was_over_gets_its_end():
    from memory_mcp import sessions
    with _life() as (d, folder):
        home, late = d / "home", _noon(1) + timedelta(hours=11, minutes=50)
        f = _session(folder, "a", _noon(1))
        dest = sessions.digest_day(_noon(1).date(), home)
        os.utime(dest, ((_noon(1) + timedelta(hours=11, minutes=35)).timestamp(),) * 2)              # the night's work, at 23:35
        _session(folder, "a", _noon(1), late, words="and it is red")
        now = datetime.combine(date.today(), datetime.min.time()) + timedelta(hours=23, minutes=35)
        assert sessions.wanting(home, now) == [_noon(1).date()]
        sessions.night(home, now)
        assert "and it is red 1" in dest.read_text(encoding="utf-8")
        os.utime(dest, (now.timestamp(),) * 2)
        assert f.exists() and sessions.wanting(home, now) == []


def test_a_record_is_not_written_over_by_what_is_left_of_its_transcripts():
    from memory_mcp import sessions
    with _life() as (d, folder):
        home, day = d / "home", _noon(2).date()
        first = _session(folder, "a", _noon(2), _noon(2) + timedelta(minutes=5))
        _session(folder, "b", _noon(2) + timedelta(hours=2), words="the other session")
        dest = sessions.digest_day(day, home)
        whole = dest.read_text(encoding="utf-8")
        first.unlink()                                                                       # as Claude Code does after thirty days
        os.utime(dest, (_noon(2).timestamp(),) * 2)
        sessions.night(home)
        sessions.digest_day(day, home)
        assert dest.read_text(encoding="utf-8") == whole and "3 entries" in whole and sessions.wanting(home) == []


def test_days_on_which_nothing_was_said_are_looked_through_once():
    from body.engines.claude_code import ClaudeCode
    from memory_mcp import sessions
    with _life() as (d, folder):
        _session(folder, "long", _noon(6), _noon(2))
        sessions.night(d / "home")
        assert store.read_json(d / "state" / "days_without_sessions.json", []) == [str(_noon(n).date()) for n in (5, 4, 3)]
        read, real = [], ClaudeCode.read_transcript.__func__
        with mock.patch.object(ClaudeCode, "read_transcript", classmethod(lambda cls, p: read.append(p.name) or real(cls, p))):
            sessions.night(d / "home")
        assert read == ["long.jsonl"], read                                                    # its first line, to know from when it is


def test_the_index_is_built_when_the_sessions_fail_and_the_failure_is_told():
    R, ran = _script("reindex"), []
    with mock.patch.object(R.subprocess, "run", lambda a, **k: ran.append(Path(a[1]).name) or subprocess.CompletedProcess(a, 3 if "sessions" in a[1] else 0)):
        assert R.main() == 3 and ran == ["sessions.py", "index.py"]


# ------------------------------------------------------------------ the copies of the sessions
def test_each_session_is_sealed_once_and_outlives_its_original():
    with _life() as (d, folder):
        safe = d / "safe"
        a = _session(folder, "a", _noon(3))
        (folder / "a" / "subagents").mkdir(parents=True)
        (folder / "a" / "subagents" / "helper.jsonl").write_text("{}\n", encoding="utf-8")
        (d / "state" / "direct-sessions").mkdir()
        (d / "state" / "direct-sessions" / "x.jsonl").write_text("{}\n", encoding="utf-8")           # the nightly file has the state
        safe.mkdir()
        said = backup.seal_sessions(safe, PHRASE, datetime(2026, 1, 1, 23, 55))
        assert said.startswith("sessions-20260101-235500.backup: 2 session files"), said
        assert backup.seal_sessions(safe, PHRASE) == "no new sessions" and b"lighthouse" not in (safe / "sessions-20260101-235500.backup").read_bytes()
        words = a.read_bytes()
        a.unlink()
        _session(folder, "b", _noon(1))
        assert "1 session files" in backup.seal_sessions(safe, PHRASE, datetime(2026, 1, 2, 23, 55))
        backup.thin(safe, 1)
        backup.restore(safe / "sessions-20260101-235500.backup", PHRASE, d / "back")
        assert (d / "back" / "sessions" / "claude_code" / a.relative_to(d / "me")).read_bytes() == words
        assert str(a) not in store.read_json(d / "state" / "sealed.json", {})
        _session(folder, "b", _noon(1), _noon(0))                                                       # it went on
        assert "1 session files" in backup.seal_sessions(safe, PHRASE, datetime(2026, 1, 3, 23, 55))
        (safe / "sessions-20260103-235500.backup").unlink()                                             # somebody deleted that one
        assert len(backup.unsealed(safe)) == 1


def test_a_great_many_sessions_are_sealed_over_several_nights_the_oldest_first():
    with _life() as (d, folder):
        safe = d / "safe"
        safe.mkdir()
        for n in (1, 2, 3):
            _session(folder, f"s{n}", _noon(n))
        size = (folder / "s1.jsonl").stat().st_size
        assert "1 more in the next nights" in backup.seal_sessions(safe, PHRASE, datetime(2026, 1, 1), most=size * 2)
        assert [f.name for f in backup.unsealed(safe)] == ["s1.jsonl"]
        assert "1 session files" in backup.seal_sessions(safe, PHRASE, datetime(2026, 1, 2), most=1)              # one that is larger than a night goes all the same
        assert not backup.unsealed(safe)


def test_the_night_keeps_its_own_copy_when_the_sessions_can_not_be_sealed():
    with _life() as (d, folder):
        _session(folder, "a", _noon(1))
        with mock.patch.dict(os.environ, {"AGENT_BACKUP_TO": str(d / "safe")}):
            with mock.patch.object(backup, "seal_sessions", side_effect=OSError("the disk is full")):
                assert "THE SESSIONS ARE NOT IN IT: the disk is full" in backup.nightly()
            assert len(list((d / "safe").glob("agent-*.backup"))) == 1
            with mock.patch.dict(os.environ, {"AGENT_BACKUP_SESSIONS": "0"}):
                assert "session" not in backup.nightly()
            assert "1 session files" in backup.nightly()


# ------------------------------------------------------------------ the morning's look
def _told(d: Path, now: datetime | None = None) -> list[str]:
    found, new = records.look(d / "home", d / "state", now or datetime.now())
    records.remember(d / "state", new)
    return [words for key, words in found if key != "second copy"]


def test_a_message_that_is_not_in_the_log_is_told_of_once():
    with _life() as (d, _):
        ago = lambda m: (datetime.now() - timedelta(minutes=m))                                          # noqa: E731
        long = "\n\n".join(f"paragraph {n} " + "words " * 60 for n in range(30))
        for who, text in (("Operator", "Did the **backup**\nfinish?"), ("Agent", "It did.\r\nAt noon."), ("Agent", long), ("Agent (message)", "One more thing")):
            daylog.append(who, text, ago(30))
        _wrote(d, "Did the **backup**\nfinish?", at=ago(30).isoformat())
        with State(d / "state") as db:
            for text in ("It did.\r\nAt noon.", long[:4000], long[4000:8000], long[8000:], "One more thing", "[runtime] Nothing starts by itself.", "[body] As it was called before.", "[proposal 7] A change", "[proposals] Waiting on you: 1",
                         "(Written 12:10; it could not be sent until now.)\n\nIt did.\r\nAt noon."):
                db.said("page", text)
            db.said("page", "a caption", "photo.png")
            db.conn.execute("UPDATE said SET at = ?", (ago(29).isoformat(),))
            db.conn.commit()
        assert _told(d) == []
        _wrote(d, "and the other thing that nobody wrote down", at=ago(28).isoformat())
        _wrote(d, "this one has only just come")
        [words] = _told(d)
        assert "1 message(s) of Operator's are not in the daily log" in words and "nobody wrote down" not in words
        assert _told(d) == []
        [words] = _told(d, datetime.now() + timedelta(hours=1))                                          # by then the last should have been in
        assert "1 message(s)" in words


def test_what_was_written_down_before_midnight_and_sent_after_it_is_not_missing():
    with _life() as (d, _):
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        daylog.append("Agent", "The kiln is off, good night.", midnight - timedelta(seconds=20))
        with State(d / "state") as db:
            db.said("page", "The kiln is off, good night.")
            db.conn.execute("UPDATE said SET at = ?", ((midnight + timedelta(seconds=5)).isoformat(),))
            db.conn.commit()
        assert _told(d, midnight + timedelta(hours=8)) == []


def test_a_memory_that_is_gone_or_empty_is_told_of_with_the_way_back():
    with _life() as (d, _):
        home, items = d / "home", d / "home" / "memory" / "items"
        for n in range(4):
            (items / f"itm_{n}.json").write_text(json.dumps({"id": f"itm_{n}", "content": "the harbour"}), encoding="utf-8")
        daylog.append("Operator", "one")
        daylog.append("Operator", "two")
        (home / "memory" / "handoff.md").write_text("one\ntwo\n", encoding="utf-8")
        _commit(home)
        assert _told(d) == []
        store.write_json(items / "itm_0.json", {"id": "itm_0", "content": "the harbour", "faded": True})         # let fade: no loss
        (home / "memory" / "handoff.md").write_text("", encoding="utf-8")                                     # written anew each day
        daylog.append("Operator", "three")
        assert _told(d) == []
        (items / "itm_1.json").unlink()
        (items / "itm_2.json").write_text("", encoding="utf-8")
        (items / "itm_3.json").write_text('{"id": "itm_3", "cont', encoding="utf-8")
        log = home / "memory" / f"{date.today()}.md"
        log.write_text("\n".join(log.read_text(encoding="utf-8").splitlines()[:3]) + "\n", encoding="utf-8")
        _commit(home, "and it is committed like that")
        [words] = _told(d)
        assert "4 file(s)" in words and "itm_1.json (gone)" in words and "itm_2.json (empty)" in words and "itm_3.json (can't be read)" in words and "line(s) gone" in words, words
        back = words.split(" show ")[1]
        assert "harbour" in sync._git(home, "show", back)[1] or "one" in sync._git(home, "show", back)[1]
        assert _told(d) == []


def test_a_project_that_is_closed_is_no_loss_and_one_that_is_gone_is():
    from body import outcomes, projects
    with _life() as (d, _):
        home = d / "home"
        for name in ("Roof", "Cellar"):
            projects.note(home, name, "goal", "Dry.")
            projects.note(home, name, "failed", "Paint: it came off.")
        ref = outcomes.promise(home, "Bring the ladder back.")["id"]
        _commit(home)
        assert _told(d) == []
        projects.note(home, "Roof", "closed", "Dry since spring.")
        assert _told(d) == []
        projects.note(home, "Roof", "goal", "The gutter.")
        outcomes.settle(home, ref, "kept", "Brought back.")
        assert _told(d) == []
        f = home / projects.FOLDER / "cellar.md"
        f.write_text("\n".join(f.read_text(encoding="utf-8").splitlines()[:3]), encoding="utf-8")                 # somebody has tidied up
        (home / outcomes.PROMISED.folder / f"{ref}.json").unlink()
        [words] = _told(d)
        assert "cellar.md" in words and "line(s) gone" in words and f"{ref}.json (gone)" in words and "roof" not in words


def test_what_came_and_went_between_two_looks_is_missed_too():
    from body import outcomes, projects
    with _life() as (d, _):
        home = d / "home"
        projects.note(home, "Kiln", "goal", "Bowls.")
        projects.note(home, "Kiln two", "goal", "Plates.")
        projects.note(home, "Kiln two", "closed", "Sold.")
        _commit(home)
        assert _told(d) == []
        a, b = (outcomes.promise(home, w)["id"] for w in ("Bring the ladder back.", "Send the plan to Ines."))
        _commit(home, "at ten")
        (home / outcomes.PROMISED.folder / f"{a}.json").unlink()
        _commit(home, "at three")
        (home / outcomes.PROMISED.folder / f"{b}.json").unlink()                        # and this one has not been committed away yet
        (home / projects.FOLDER / "kiln.md").unlink()                                   # another closed one whose name begins the same is not it
        with mock.patch.object(records, "_wrong_with", side_effect=OSError("in use")):
            assert "could not be looked through" in _told(d)[0]
        [words] = [w for w in _told(d) if "memory" in w]                                # what could not be looked through is not given up for it
        assert f"{a}.json (gone)" in words and f"{b}.json (gone)" in words and "kiln.md (gone)" in words, words
        sync._git(home, "checkout", "--", "memory")
        (home / outcomes.PROMISED.folder / f"{a}.json").unlink(missing_ok=True)
        assert not [w for w in _told(d) if "memory" in w]


def test_a_further_day_without_a_record_is_told_of_as_well():
    days = [date(2026, 12, 1)]
    with _home() as (d, _ix, _s), mock.patch.object(records, "missed_days", lambda h, now: days):
        assert "1 day(s) is missing" in "".join(_told(d))
        assert not [w for w in _told(d) if "day(s)" in w]
        days.append(date(2026, 12, 3))
        assert "1 day(s) is missing, the first of 2026-12-03" in "".join(_told(d))


def test_erased_words_are_not_missed():
    with _life() as (d, _):
        home = d / "home"
        daylog.append("Operator", "my old address")
        _commit(home)
        assert _told(d) == []
        log = home / "memory" / f"{date.today()}.md"
        log.write_text(log.read_text(encoding="utf-8").replace("my old address", "[erased]"), encoding="utf-8")
        sync._git(home, "add", "-A")
        sync._git(home, *sync.AUTHOR, "commit", "-q", "--amend", "-m", "anew")
        sync._git(home, "reflog", "expire", "--expire=now", "--all")
        sync._git(home, "gc", "-q", "--prune=now")
        assert _told(d) == []


def test_who_erases_words_is_told_which_copies_still_have_them():
    import scripts.erase as E
    from test_memory import _erase
    with _life() as (d, folder), mock.patch.object(E.sys, "executable", python()):
        daylog.append("Operator", "my old address is Harbour Lane 4")
        _session(folder, "a", _noon(1), words="Harbour Lane 4")
        with mock.patch.dict(os.environ, {"AGENT_BACKUP_TO": str(d / "safe")}):
            assert "backups in" not in _erase("Harbour Lane 4")[1]
            daylog.append("Operator", "my old address is Harbour Lane 4")
            _session(folder, "a", _noon(1), words="Harbour Lane 4")
            backup.nightly()
            said = _erase("Harbour Lane 4")[1]
            assert "The 2 backups in" in said and "kept for good" in said, said
            for f in (d / "safe").iterdir():
                f.unlink()
            backup.nightly()                                         # from what is left, and that no longer has them
            [f] = (d / "safe").glob("sessions-*")
            backup.restore(f, PHRASE, d / "back")
            assert b"[erased]" in b"".join(p.read_bytes() for p in (d / "back").rglob("*.jsonl"))


def test_what_a_second_copy_there_is():
    with _life() as (d, folder):
        home, safe, now = d / "home", d / "safe", datetime.now()
        assert "exists only on this computer" in records.copies(home, now)["trouble"]
        found, new = records.look(home, d / "state", now)
        assert [k for k, _ in found] == ["second copy"]
        records.remember(d / "state", new)
        assert not records.look(home, d / "state", now)[0]                                       # once, and no more until it has been right
        with mock.patch.dict(os.environ, {"AGENT_BACKUP_TO": str(safe)}):
            assert "There is no backup in" in records.copies(home, now)["trouble"] and records.copy_is_late(now)
            backup.nightly()
            got = records.copies(home, now)
            assert not got["trouble"] and "on the same disk" in got["there"] and not records.copy_is_late(now)
            assert "of 20" in records.copies(home, now + timedelta(days=3))["trouble"]
            assert overview.look(d / "state", home)["copies"] == got
        daylog.append("Operator", "the harbour closes at four")
        _commit(home)
        subprocess.run([sync.GIT, "init", "-q", "--bare", str(d / "away")], check=True)
        sync._git(home, "remote", "add", "origin", str(d / "away"))
        assert "exists only on this computer" in records.copies(home, now)["trouble"]                          # named, and nothing was ever sent there
        sync._git(home, "push", "-q", "-u", "origin", "main")
        got = records.copies(home, now)
        assert not got["trouble"] and "at the remote" in got["there"] and "messages and the full sessions are in no backup" in got["there"]


def test_a_running_body_hears_of_a_folder_that_the_setup_has_named_since():
    from body import paths
    with _life() as (d, folder), mock.patch.object(paths, "ENV_FILE", d / ".env"):
        os.environ.pop("AGENT_BACKUP_PASSPHRASE"), os.environ.pop("AGENT_BACKUP_TO")
        (d / ".env").write_text("AGENT_CHANNELS=none\n", encoding="utf-8")
        try:
            assert "exists only on this computer" in records.copies(d / "home", datetime.now())["trouble"] and "is not set" in backup.nightly()
            (d / ".env").write_text(f"AGENT_BACKUP_TO={d / 'safe'}\nAGENT_BACKUP_PASSPHRASE={PHRASE}\n", encoding="utf-8")       # another process, as far as this one knows
            assert records.copy_is_late(datetime.now()) and "read back whole" in backup.nightly()
            assert not records.copies(d / "home", datetime.now())["trouble"]
        finally:
            paths.look_again()


def test_sessions_that_wait_too_long_for_their_copy_are_told_of():
    with _life() as (d, folder):
        safe = d / "safe"
        safe.mkdir()
        _session(folder, "a", _noon(9))
        _session(folder, "b", _noon(1))
        with mock.patch.dict(os.environ, {"AGENT_BACKUP_TO": str(safe)}):
            from memory_mcp import sessions
            sessions.night(d / "home")
            assert any("1 full session record(s) are in no backup" in w for w in _told(d))
            backup.seal_sessions(safe, PHRASE, most=1)                                            # the others are on their way
            _session(folder, "c", _noon(8))
            sessions.night(d / "home")
            assert _told(d) == []


def test_the_morning_makes_up_for_a_night_the_computer_was_off():
    from body.config import load
    with _life() as (d, folder):
        _session(folder, "friday", _noon(3))
        sent = []
        with mock.patch.dict(os.environ, {"AGENT_BACKUP_TO": str(d / "safe"), "AGENT_CHANNELS": "none"}):
            cfg = load()
            assert records.missed_days(cfg.home, datetime.now()) == [_noon(3).date()]
            said = housekeeping.records_check(cfg)
            assert "the record of earlier days made up for; the backup made up for; everything is on record" == said, said
            assert (d / "home" / "memory" / "sessions" / f"{_noon(3).date()}.md").is_file() and list((d / "safe").glob("agent-*")) and list((d / "safe").glob("sessions-*"))
            assert housekeeping.records_check(cfg) == "everything is on record"
        # what can't be made up for is told, and told again in the next try when the message did not go
        _session(folder, "saturday", _noon(2))

        class Talk:
            works = False

            def __init__(self, cfg): pass
            def __len__(self): return 1

            def send(self, text):
                sent.append(text)
                return self.works, "the network is down"
        with mock.patch("body.channels.Channels", Talk), mock.patch.object(housekeeping, "run_script", side_effect=housekeeping.CameToNothing("no python")):
            _raises(housekeeping.CameToNothing, "was not sent", lambda: housekeeping.records_check(cfg))
            Talk.works = True
            said = housekeeping.records_check(cfg)
        assert "could not be made up for (no python)" in said and len(sent) == 2 and sent[0] == sent[1]
        assert "the session record of 1 day(s) is missing" in sent[1] and "exists only on this computer" in sent[1]
        assert "missing" in (d / "home" / "memory" / f"{date.today()}.md").read_text(encoding="utf-8")


def test_the_morning_look_is_on_the_plan_and_needs_no_mind():
    row = next(r for r in json.loads((RUNTIME / "config" / "drives.json").read_text(encoding="utf-8")) if r["task" if "task" in r else "name"] == "records_check")
    assert row["needs_model"] is False and row["task"] in housekeeping.TASKS
    with _life() as (d, _):
        out = subprocess.run([python(), str(RUNTIME / "scripts" / "status.py")], capture_output=True, text=True, encoding="utf-8",
                             env={**os.environ, "AGENT_ENV_FILE": "none"}).stdout
        assert "== backup" in out and "TROUBLE: There is no backup" in out, out
