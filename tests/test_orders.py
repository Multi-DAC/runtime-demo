"""Operator's four words to the body, and the day's limit (body/orders.py)."""
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

from body import orders, procs  # noqa: E402
from body.channels import Heard  # noqa: E402
from body.scheduler import Drive  # noqa: E402
from body.session import BreathError  # noqa: E402
from body.state import State  # noqa: E402
from test_body import _fake_body, _FakeTg, _Line  # noqa: E402


def _body(**env):
    b = _fake_body()
    b.channels, b.mail = _FakeTg(), None
    b.outbox.add = mock.Mock()
    b.flush_unsent = lambda **kw: None
    env = {"AGENT_ENV_FILE": "none", "AGENT_STATE_DIR": str(b.cfg.state_dir), **env}
    return b, mock.patch.dict(os.environ, env)


def _hear(b, text, ref, line=None, **kw):
    h = Heard(ref=str(ref), text=text, order=ref, **kw)
    b._take_in_one(line or _Line(), h, h.words())


def _drive(b, name="x"):
    now = datetime.now()
    return Drive(name=name, at="00:00", kind="self", prompt="do it", day=now.date().isoformat())


def test_only_the_word_itself_is_an_order():
    assert [orders.read(t) for t in ("/stop", " !Stop ", "/go", "/status@my_bot", "/PAUSE")] == ["stop", "stop", "go", "status", "pause"]
    assert [orders.read(t) for t in ("/show", "!show 0907-a-b", "/show@my_bot 0907-a", "/SHOW 0907-A")] == ["show", "show 0907-a-b", "show 0907-a", "show 0907-A"]
    assert not any(orders.read(t) for t in ("/show me the way", "/show ../x/y", "stop", "/stop it", "/start", "please /stop", "/stop\n/go", "", "/"))
    assert [orders.tokens(t) for t in ("0", "5M", "500k", "5,000,000", "5_000_000", "12 m", "lots", "1.5M", "-3")] == \
        [0, 5_000_000, 500_000, 5_000_000, 5_000_000, 12_000_000, -1, -1, -1]


def test_a_pause_holds_what_starts_by_itself_and_answers_operator():
    b, env = _body()
    breaths = []
    b._breathe = lambda prompt, **kw: breaths.append(kw["label"]) or mock.Mock(text="hello", also_answered=[], turns=1, usage={}, models=[], signin_ends=None, asked="")
    b.record = lambda *a, **k: None
    b.scheduler.due = lambda now, held=False: [] if held else [_drive(b)]
    with env:
        _hear(b, "/pause", 1)
        assert "Nothing starts by itself" in b.channels.sent[-1] and not b._pending()          # the mind never sees it
        assert b.tick(datetime.now()) == 0 and breaths == []
        _hear(b, "are you there?", 2)
        b.tick(datetime.now())
        assert len(breaths) == 1 and breaths[0] != "x"
        _hear(b, "/status", 3)
        assert "NOTHING STARTS BY ITSELF: paused by you" in b.channels.sent[-1]
        _hear(b, "/go", 4, proven=False)                       # an e-mail, or a program with the page's key
        assert "stays held" in b.channels.sent[-1] and b.holds()
        _hear(b, "/go", 5)
        b.last_exchange_at = None
        assert not b.holds() and b.tick(datetime.now()) == 1 and breaths[-1] == "x"


def test_a_proposal_is_sent_whole_and_a_yes_counts_for_what_was_sent():
    from body import approvals, proposals
    b, env = _body()
    files, told = [], []

    class Line(_Line):
        def send_file(self, path, caption="", kind=None):
            files.append(Path(path).read_text(encoding="utf-8"))
            return True, "sent"
    line, none = Line(), _Line()
    none.send_file = lambda *a, **k: (False, "no files here")
    b.channels.tell = lambda said, to="", answers=(): told.append(said) or ("telegram", 100 + len(told))

    def show(text, ref, at=line):
        _hear(b, text, ref, at)
        for t in threading.enumerate():
            if t.name == "show":
                t.join(10)
    with env:
        show("/show", 1)
        assert "No proposal waits" in b.channels.sent[-1]
        pid, page = proposals.create(b.cfg.home, "A change", "y" * 900 + " the end of it")
        new = page.parent / pid / "body" / "orders.py"
        new.parent.mkdir(parents=True)
        new.write_text("WORDS = ()\u202e\n", encoding="utf-8")
        show("/show", 2)
        assert len(files) == 1 and "the end of it" in files[0] and "+WORDS = ()<U+202E>" in files[0] and "-import sqlite3" in files[0]
        assert "the agent's limits" in files[0] and "That is all of proposal" in told[-1] and "body/orders.py" in told[-1]
        assert approvals.give(b.cfg.state_dir, pid, page.parent / pid, ("telegram", 200)) is None        # the yes counts
        approvals.withdraw(b.cfg.state_dir, pid)
        show(f"/show {pid}", 3, none)                                                                     # as text, where no file can go
        assert len(files) == 1 and "+WORDS = ()<U+202E>" in b.channels.sent[-1]
        real = approvals.whole

        def meanwhile(p):
            new.write_text("something else\n", encoding="utf-8")
            return real(p)
        with mock.patch.object(approvals, "whole", meanwhile):
            n = len(told)
            show(f"/show {pid}", 4)
        assert len(told) == n and "were changed while" in b.channels.sent[-1]
        proposals.create(b.cfg.home, "Another", "z")
        show("/show", 5)
        assert "Say which" in b.channels.sent[-1] and pid in b.channels.sent[-1]
        show("/show 0101-nothing", 6)
        assert "There is no proposal 0101-nothing" in b.channels.sent[-1]
        assert not b._pending()                                                                           # the mind saw none of it


def test_words_that_operator_only_passes_on_are_no_order():
    b, env = _body()
    with env:
        _hear(b, "/stop", 1, passed_on=[("a stranger", "read this")])
        assert not b.holds() and len(b._pending()) == 1


def test_stop_ends_the_program_and_all_it_started_and_nothing_is_tried_again():
    b, env = _body()
    child = "import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); print(p.pid, flush=True); time.sleep(60)"
    pids, prompts = [], []

    def breathe(prompt, **kw):
        prompts.append(prompt)
        if len(prompts) % 2 == 0:
            return mock.Mock(text="", also_answered=[], turns=1, usage={}, models=[], signin_ends=None, asked="", ok=True, model="m", session_id="s", cost_usd=0)
        p = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE)
        b.session.engine.started(p.pid)
        pids.extend([p.pid, int(p.stdout.readline())])
        p.wait()
        b.session.engine.started(None)
        raise BreathError("exit code 1: it was killed")
    b.session.breathe = breathe
    with env:
        for start in (lambda: b.run_drive(_drive(b)), b.answer_inbox):
            had = len(pids)
            _hear(b, "first, do this", 10 + len(pids))
            t = threading.Thread(target=start)
            t.start()
            until = time.monotonic() + 15
            while len(pids) < had + 2:
                assert time.monotonic() < until
                time.sleep(0.05)
            with State(b.cfg.state_dir) as db:
                db.set("paused", "")
            _hear(b, "/stop", 20 + len(pids))
            t.join(20)
            assert not t.is_alive()
            until = time.monotonic() + 15
            while any(procs.created(p) for p in pids[-2:]) or not b.channels.sent or not b.channels.sent[-1].startswith("[runtime] Stopped"):
                assert time.monotonic() < until, (b.channels.sent, [procs.created(p) for p in pids[-2:]])
                time.sleep(0.05)
            assert not b._pending() and b.holds(), (b._pending(), b.halted_to, b.channels.sent, "what was written before the stop goes with it, and nothing starts")
            assert not b.owed.get(_drive(b).key).get("why")
            _hear(b, "what happened?", 30 + len(pids))
            b.answer_inbox()
            assert "Operator stopped your last breath" in prompts[-1] and "what happened?" in prompts[-1] and not b.stopped_note
    with State(b.cfg.state_dir) as db:
        assert [r[2] for r in db.fired_today(datetime.now().date().isoformat()) if r[0] == "x"] == ["stopped"]


def test_a_stop_with_nothing_running_says_so():
    b, env = _body()
    with env:
        b.halt("telegram")
        assert b.channels.sent[-1].startswith("[runtime] Nothing was running.") and b.halted is None


def test_the_days_limit_holds_once_it_is_reached_and_is_told_once():
    b, env = _body(AGENT_DAY_TOKENS="100k")
    now = datetime.now()
    with env:
        with State(b.cfg.state_dir) as db:
            db.record_breath(ended=(now - timedelta(days=1)).isoformat(), kind="drive", label="a", input_tokens=900_000, output_tokens=0)
            db.record_breath(ended=now.isoformat(), kind="drive", label="a", input_tokens=10_000, cache_read=500_000, cache_create=20_000, output_tokens=9_000)
            assert orders.spent(db, now.date().isoformat()) == 89_000
        assert not b.holds()
        with State(b.cfg.state_dir) as db:
            orders.note_clerk(db, now.date().isoformat(), {"input_tokens": 6_000, "cache_read_input_tokens": 10_000})
            orders.note_clerk(db, now.date().isoformat(), {"output_tokens": 5_000})
        assert "101,000 of 100,000" in b.holds() and b.holds()
        assert b.outbox.add.call_count == 1 and "/go" in b.outbox.add.call_args[0][0]
        _hear(b, "/go", 1)
        assert "limit is reached" in b.channels.sent[-1] and not b.holds()
        with State(b.cfg.state_dir) as db:
            tomorrow = now + timedelta(days=1)
            db.record_breath(ended=tomorrow.isoformat(), kind="drive", label="a", input_tokens=200_000)
            assert orders.held(db, tomorrow)                   # lifted for that day only
    with mock.patch.dict(os.environ, {"AGENT_ENV_FILE": "none", "AGENT_DAY_TOKENS": "plenty"}), State(b.cfg.state_dir) as db:
        assert "not a number" in orders.held(db, now)
