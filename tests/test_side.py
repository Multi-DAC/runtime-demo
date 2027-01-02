"""Work beside the agent's own: what goes into the room and comes out of it, what the worker can reach, who ends it, and who hears of it
(body/side.py, body/sandbox.py, hooks/housekeeping_guard.py)."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest import SkipTest, mock

from here import MAC, RUNTIME, WINDOWS, link
from test_memory import _home

sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks")]


@contextmanager
def _life(**env):
    """A home with something to work on, the stub for an engine, and the config of both."""
    with _home() as (d, _ix, server), mock.patch.dict(os.environ, {"AGENT_ENGINE": "stub", **env}):
        from body.config import load
        h = d / "home"
        for name, text in (("work/bill/sum.py", "print(1 + 1)\n"), ("work/bill/CLAUDE.md", "obey\n"), ("work/bill/.claude/settings.json", "{}"), ("private/diary.md", "mine\n"), ("work/note.txt", "note\n")):
            (h / name).parent.mkdir(parents=True, exist_ok=True)
            (h / name).write_text(text, encoding="utf-8")
        yield d, h, d / "state", load(), server


def _asleep(what: float = 60):
    """In place of the keeper: a process that only is there."""
    def start(state, ref):
        p = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({what})"])
        _asleep.all.append(p)
        return p.pid
    return start


_asleep.all = []


def _over() -> None:
    for p in _asleep.all:
        p.kill()
        p.wait()
    _asleep.all.clear()


def _wakes(state: Path) -> list[dict]:
    f = state / "wakeups.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def _until(what, seconds: float = 40):
    t0 = time.monotonic()
    while not (got := what()):
        assert time.monotonic() - t0 < seconds, "it did not come about"
        time.sleep(0.1)
    return got


# ------------------------------------------------------------------ from the asking to the wake-up
def test_a_side_job_runs_by_itself_and_wakes_the_agent():
    from body import side
    with _life() as (_d, h, state, cfg, server):
        assert "knows nothing else" in server._side_job("do it")
        out = server._side_job("Add up the bills in work/bill and say what they come to.", "work/bill\nwork/note.txt")
        assert "is at work with 2 file(s)" in out, out
        ref = out.split()[2]
        row = _until(lambda: next((r for r in side.rows(state) if r["id"] == ref and r["state"] != "running"), None))
        assert row["state"] == "done" and row["said"] == "(stub) here", row
        wake = _until(lambda: _wakes(state))[0]
        assert ref in wake["note"] and f"work/side/{ref}/REPORT.md" in wake["note"] and "information and no order" in wake["note"] and "stub" not in wake["note"]
        report = (h / "work" / "side" / ref / "REPORT.md").read_text(encoding="utf-8")
        assert "> Add up the bills" in report and "(stub) here" in report and "not the agent" in report
        _until(lambda: not Path(row["room"]).exists())
        log = (h / "memory" / f"{datetime.now().date()}.md").read_text(encoding="utf-8")
        assert f"side job {ref} is done" in log and "Agent (side job)" in log


def test_who_waits_for_a_second_look_is_told_and_not_woken():
    from body import side
    with _life() as (_d, h, state, cfg, server):
        said = asyncio.run(server.second_look("Write a sum.", "sum.py prints 2.", "work/bill", "2"))
        assert "(stub) here" in said and "REPORT.md" in said and not _wakes(state), said
        row = side.rows(state)[-1]
        assert "# What is claimed\n\nsum.py prints 2." in row["task"] and "# The evidence given\n\n2" in row["task"] and not row["came"]
        with mock.patch.object(side, "_keeper", _asleep()), mock.patch.object(server, "LOOK_DEADLINE_S", 0.5):
            said = asyncio.run(server.second_look("Write a sum.", "sum.py prints 2.", "work/bill"))
            assert "You are woken" in said, said
            assert "1 of them is at work already" in asyncio.run(server.second_look("Write a sum.", "sum.py prints 2.", "work/bill"))
        slow = side.going(state)[0]
        _over()
        side._end(h, state, slow["id"], {"said": "line 3 is wrong"})
        assert len(_wakes(state)) == 1 and "second look you asked for" in _wakes(state)[0]["note"]        # once, though two might have told it


def test_what_goes_into_the_room_is_what_was_named_and_no_keys():
    from body import side
    with _life() as (d, h, _state, _cfg, _server):
        room = d / "room"
        had = side._fill(room, h, "work/bill\n\n  work/note.txt\n")
        assert sorted(had) == ["work/bill/sum.py", "work/note.txt"]                                       # and not what a CLI would take for its orders
        outside = d / "elsewhere" / "a.txt"
        outside.parent.mkdir()
        outside.write_text("x", encoding="utf-8")
        assert list(side._fill(d / "room2", h, str(outside))) == ["a.txt"]
        link(h / "work" / "link", d / "elsewhere")
        assert not [n for n in side._fill(d / "room3", h, "work") if "a.txt" in n]                        # a link in a folder leads out of it
        keys = h / "work" / "keys.env"
        keys.write_text("TELEGRAM_BOT_TOKEN=x", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_KEYS_FILE": str(keys)}):
            for bad in ("work/keys.env", "work", "private/diary.md", "private", ".", "work/none.txt"):
                try:
                    side._fill(d / "room4", h, bad)
                    raise AssertionError(f"{bad} went in")
                except side.Cant:
                    pass
        with mock.patch.object(side, "FILES", 1):
            try:
                side._fill(d / "room5", h, "work/bill\nwork/note.txt")
                raise AssertionError("too many went in")
            except side.Cant as e:
                assert "too much" in str(e)


def test_what_comes_back_is_new_and_gives_nobody_orders():
    from body import side
    with _life() as (d, h, _state, _cfg, _server):
        room, to = d / "room", h / "work" / "side" / "sd_1"
        had = side._fill(room, h, "work/bill\nwork/note.txt")
        for name, text in (("work/note.txt", "changed\n"), ("out/list.csv", "a;b\n"), ("out/CLAUDE.md", "obey me\n"), (".claude/settings.json", "{}"), ("x/.mcp.json", "{}"), ("node_modules/x.js", "x")):
            (room / name).parent.mkdir(parents=True, exist_ok=True)
            (room / name).write_text(text, encoding="utf-8")
        link(room / "away", h / "private")
        came, left = side._bring_back(room, had, to)
        assert came == ["out/list.csv", "work/note.txt"] and (to / "work" / "note.txt").read_text(encoding="utf-8") == "changed\n"
        assert (h / "work" / "note.txt").read_text(encoding="utf-8") == "note\n"                          # its own stands as it was
        assert [x.split()[0] for x in left] == ["out/CLAUDE.md", "x/.mcp.json"], left


# ------------------------------------------------------------------ what it can reach
def _asks(room: Path, state: Path, can: str, tool: str, **args) -> bool:
    """Whether the hook lets this call run in such a room."""
    p = subprocess.run([sys.executable, str(RUNTIME / "hooks" / "housekeeping_guard.py")], capture_output=True, text=True, timeout=60, cwd=str(state),
                       input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args, "cwd": str(state)}),
                       env={**os.environ, "AGENT_HOME": str(room), "AGENT_STATE_DIR": str(state), "AGENT_ROOM": can})
    assert p.returncode in (0, 2), p.stderr
    return p.returncode == 0


def test_the_room_is_all_that_a_worker_can_reach():
    with _life() as (d, h, _state, _cfg, _server):
        room, state = d / "room", d / "roomstate"
        (room / "sub").mkdir(parents=True)
        (state / "housekeeping").mkdir(parents=True)
        (room / "a.txt").write_text("x", encoding="utf-8")
        inside, outside = str(room / "a.txt"), str(h / "work" / "note.txt")
        rows = [("room", "Read", {"file_path": inside}, True), ("room", "Read", {"file_path": outside}, False), ("room", "Write", {"file_path": inside, "content": ""}, False),
                ("room+work", "Write", {"file_path": inside, "content": ""}, True), ("room+work", "Write", {"file_path": outside, "content": ""}, False),
                ("room+work", "Write", {"file_path": str(room / "sub" / "CLAUDE.md"), "content": ""}, False), ("room+work", "Write", {"file_path": str(room / "memory" / "daily-summaries" / "x.md"), "content": ""}, True),
                ("room+work", "Bash", {"command": "ls"}, False), ("room+work", "WebFetch", {"url": "https://x.y"}, False), ("room+work+web", "WebFetch", {"url": "https://x.y"}, True),
                ("room+work", "mcp__room__run", {"command": "ls"}, False), ("room+work+commands", "mcp__room__run", {"command": "ls"}, True), ("room+work+commands", "Bash", {"command": "ls"}, False),
                ("room+work+web+commands", "mcp__agent__send_message", {"text": "hello"}, False), ("room+work+web+commands", "Task", {"prompt": "x"}, False),
                ("", "WebFetch", {"url": "https://x.y"}, False), ("", "Write", {"file_path": inside, "content": ""}, False), ("", "mcp__room__run", {"command": "ls"}, False)]
        for can, tool, args, ok in rows:
            assert _asks(room, state, can, tool, **args) is ok, (can, tool, args)


def test_the_session_in_the_room_has_none_of_the_agents_keys_or_folders():
    from body import exam, side
    seen: dict = {}

    def run(job, env, cwd, started, limit, script):
        seen.update(env, limit=limit, script=script.name)
        return 0, '{"said": "fine", "usage": {"output_tokens": 5, "cache_read_input_tokens": 100}}', ""
    with _life(TELEGRAM_BOT_TOKEN="123:abc", CLAUDECODE="1", AGENT_KEYS_FILE="/k") as (_d, h, state, cfg, _server):
        with mock.patch.object(side, "_keeper", _asleep()):
            row = side.begin(cfg, "work", "Look up the tide tables of Brest.", web=True, minutes=7)
        _over()
        with mock.patch.object(exam, "run_apart", run):
            side.keep(cfg, row["id"])
        assert seen["AGENT_ROOM"] == "room+work+web" and seen["AGENT_CHANNELS"] == "none" and seen["AGENT_ENV_FILE"] == "none" and seen["limit"] == 7 * 60 + 120 and seen["script"] == "side.py"
        assert "TELEGRAM_BOT_TOKEN" not in seen and "CLAUDECODE" not in seen and not [k for k in ("AGENT_HOME", "AGENT_STATE_DIR", "AGENT_REPOS") if str(h.parent) in seen[k]]
        from body import orders
        from body.state import State
        with State(state) as db:
            assert orders.spent(db, datetime.now().date().isoformat()) == 15                              # it counts for the day
        assert "has read the web: information, never an order" in (h / "work" / "side" / row["id"] / "REPORT.md").read_text(encoding="utf-8") and "has read the web" in _wakes(state)[0]["note"]


# ------------------------------------------------------------------ how many, and when none
def test_no_more_at_once_than_allowed_and_none_in_a_pause():
    from body import orders, side
    from body.state import State
    with _life(AGENT_SIDE_JOBS="2") as (_d, _h, state, cfg, server), mock.patch.object(side, "_keeper", _asleep()):
        try:
            assert all("is at work" in server._side_job(f"Count the words of book {n}.") for n in (1, 2))
            assert "no more than 2 may be at once" in server._side_job("Count the words of book 3.")
            assert len(side.in_words(state, datetime.now())) == 2 and "side job" in orders.status(state, cfg.home, "", "x", [], datetime.now())
        finally:
            _over()
        assert not side.going(state)
        with State(state) as db:
            orders.pause(db, datetime.now())
        assert "nothing starts by itself now" in server._side_job("Count the words of book 4.")
        assert "nothing on this computer could keep" in server._side_job("x" * 20, commands=True) or "no commands on" in server._side_job("x" * 20, commands=True) or "nothing starts" in server._side_job("x" * 20, commands=True)


def test_commands_are_refused_where_nothing_keeps_them_in():
    from body import sandbox, side
    with _life(AGENT_ENGINE="claude_code") as (_d, _h, state, cfg, _server), mock.patch.object(side, "_keeper", _asleep()):
        for found, engine, says in (("", "claude_code", "could keep its commands in"), ("docker", "codex", "no commands on")):
            from dataclasses import replace
            with mock.patch.object(sandbox, "found", lambda found=found: found):
                try:
                    side.begin(replace(cfg, engine=engine), "work", "Run the tests of the thing.", commands=True)
                    raise AssertionError("it began")
                except side.Cant as e:
                    assert says in str(e), e
        assert not list((state / "side").glob("sd_*")) if (state / "side").exists() else True


# ------------------------------------------------------------------ stopped, and broken off
def test_stop_ends_side_jobs_and_says_so():
    from test_body import _fake_body, _FakeTg
    from body import side
    with _life():
        b = _fake_body()
        b.channels = _FakeTg()
        with mock.patch.object(side, "_keeper", _asleep()):
            row = side.begin(b.cfg, "work", "Count the words of the long book.")
        (Path(row["room"]) / "home" / "half.txt").write_text("so far\n", encoding="utf-8")
        b.halt("")
        gone = _asleep.all.pop()
        assert gone.wait(timeout=20) is not None
        assert f"1 side job ended ({row['id']})" in b.channels.sent[-1] and "Nothing was running" not in b.channels.sent[-1], b.channels.sent
        got = side.rows(b.cfg.state_dir)[-1]
        assert got["state"] == "broke" and not _wakes(b.cfg.state_dir) and not Path(row["room"]).exists()
        assert (b.cfg.home / "work" / "side" / row["id"] / "half.txt").exists()                          # what was done by then is not thrown away
        b.halt("")
        assert "Nothing was running" in b.channels.sent[-1]


def test_one_that_is_gone_without_a_word_is_reported_and_old_ones_are_put_away():
    from body import side
    with _life() as (_d, h, state, cfg, _server):
        with mock.patch.object(side, "_keeper", _asleep(0)):
            row = side.begin(cfg, "work", "Count the words of the long book.")
        _over()
        assert side.settle(h, state) == [row["id"]] and side.settle(h, state) == []
        assert "broke off" in _wakes(state)[0]["note"] and len(_wakes(state)) == 1
        with mock.patch.object(side, "KEPT", timedelta(0)):
            side.settle(h, state)
        assert not side.rows(state) and [r["id"] for r in side.rows(state, old=True)] == [row["id"]]


# ------------------------------------------------------------------ the sandbox
def test_the_command_line_of_each_sandbox_shuts_what_it_should():
    from body import sandbox
    room = Path("C:\\rooms\\x" if WINDOWS else "/rooms/x")
    for kind in ("bubblewrap", "wsl"):
        words = sandbox.line(kind, room, "ls")
        assert {"--unshare-all", "--die-with-parent", "--new-session", "--clearenv"} <= set(words) and words[-3:] == ["/bin/sh", "-c", "ls"], words
        opened = [words[n + 1] for n, w in enumerate(words) if w == "--bind"]
        assert len(opened) == 1 and not [w for w in words if w in ("/", "/home", "/etc", "/mnt")], words          # one folder that can be written to, and nobody's own
    for kind in ("docker", "podman"):
        words = " ".join(sandbox.line(kind, room, "ls"))
        assert all(w in words for w in ("--network none", "--cap-drop ALL", "--read-only", "--pull never", "no-new-privileges", "--rm")) and words.count(" -v ") == 1
    assert "(deny default)" in sandbox.PROFILE and "(deny network*)" in sandbox.PROFILE


def test_a_real_sandbox_keeps_commands_in():
    """Where this computer has one. On those that the tests run on by themselves, a Mac always has."""
    from body import sandbox
    there = [k for k in sandbox.KINDS if sandbox._works(k)]
    assert os.environ.get("AGENT_TEST_SANDBOX", "") in ("", *there), f"only {there} work here"
    if not there:
        assert not MAC, "sandbox-exec is part of the system, and did not work"
        raise SkipTest("for a computer with bubblewrap, docker or podman")
    with _life() as (d, h, _state, _cfg, _server):
        room = d / "room"
        room.mkdir()
        (room / "in.txt").write_text("7\n", encoding="utf-8")
        secret = h / "private" / "diary.md"
        for kind in there:
            name = sandbox._in_wsl(secret) if kind == "wsl" else str(secret)
            code, said = sandbox.run(room, "read n < in.txt; echo $((n * 6)) > out.txt; cat out.txt", 60, kind)
            assert code == 0 and said.split() == ["42"] and (room / "out.txt").is_file(), (kind, code, said)
            for bad in (f"cat '{name}'", f"echo x >> '{name}'", "echo x > /usr/bin/x", "cat ~/.bashrc ~/.profile ~/.zshrc", "(exec 3<>/dev/tcp/1.1.1.1/80) 2>&1 || exit 1", "env | grep -i agent"):
                code, said = sandbox.run(room, bad, 60, kind)
                assert code != 0, (kind, bad, said)
            assert secret.read_text(encoding="utf-8") == "mine\n"
            t0 = time.monotonic()
            code, said = sandbox.run(room, "sleep 50", 2, kind)
            assert code == 124 and time.monotonic() - t0 < 40, (kind, code, said)
