"""Work beside the agent's own: what goes into the room and comes out of it, what the worker can reach, who ends it, and who hears of it
(body/side.py, body/sandbox.py, hooks/housekeeping_guard.py)."""
from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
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
        assert "is at work with 3 file(s)" in out and "They did not get: work/bill/.claude/settings.json" in out, out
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
        assert sorted(had) == ["work/bill/CLAUDE.md.txt", "work/bill/sum.py", "work/note.txt"]             # what a CLI would take for its orders is a text here
        side._fill(d / "room1", h, "work/bill", kept := [])
        assert kept == ["work/bill/.claude/settings.json (settings of a CLI)"] and "work/bill/.claude/settings.json" in side.left_out({"out": kept}) and not side.left_out({"out": []})
        outside = d / "elsewhere" / "a.txt"
        outside.parent.mkdir()
        outside.write_text("x", encoding="utf-8")
        assert list(side._fill(d / "room2", h, str(outside))) == ["a.txt"]
        link(h / "work" / "link", d / "elsewhere")
        assert not [n for n in side._fill(d / "room3", h, "work") if "a.txt" in n]                        # a link in a folder leads out of it
        keys = h / "work" / "keys.env"
        keys.write_text("TELEGRAM_BOT_TOKEN=x", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_KEYS_FILE": str(keys)}):
            for bad in ("work/keys.env", "work", "private/diary.md", "Private/diary.md", "private", "PRIVATE", ".", "work/none.txt"):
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


def test_two_files_of_one_name_are_both_there_and_no_folder_brings_the_home_along():
    from body import side
    with _life() as (d, h, state, _cfg, _server):
        for n in ("old", "new"):
            (d / "else" / n).mkdir(parents=True)
            (d / "else" / n / "report.md").write_text(n, encoding="utf-8")
        had = side._fill(d / "room", h, "\n".join(str(d / "else" / n / "report.md") for n in ("old", "new", "old")))
        assert sorted(had) == ["new/report.md", "report.md"] and (d / "room" / "new" / "report.md").read_text(encoding="utf-8") == "new"
        for bad in (d, h.parent, state):
            try:
                side._fill(d / "room2", h, str(bad))
                raise AssertionError(f"{bad} went in")
            except side.Cant:
                pass


def test_what_comes_back_is_new_and_gives_nobody_orders():
    from body import side
    with _life() as (d, h, _state, _cfg, _server):
        room, to = d / "room", h / "work" / "side" / "sd_1"
        had = side._fill(room, h, "work/bill\nwork/note.txt")
        for name, text in (("work/note.txt", "changed\n"), ("out/list.csv", "a;b\n"), ("out/CLAUDE.md", "obey me\n"), (".claude/settings.json", "{}"), ("x/.mcp.json", "{}"), ("node_modules/x.js", "x")):
            (room / name).parent.mkdir(parents=True, exist_ok=True)
            (room / name).write_text(text, encoding="utf-8")
        link(room / "away", h / "private")
        for name in ("REPORT.md", "its-REPORT.md", "out/CLAUDE.local.md", "out/.claude/skills/x/SKILL.md", ".github/copilot-instructions.md"):
            (room / name).parent.mkdir(parents=True, exist_ok=True)
            (room / name).write_text("its own words\n", encoding="utf-8")
        (room / "a.bin").write_bytes(b"x" * 90)
        with mock.patch.object(side, "ONE", 50), mock.patch.object(side, "BYTES", 100):
            came, left = side._bring_back(room, had, to)
        names = [x.split(" ")[0] for x in came]
        assert sorted(names) == sorted(["its-REPORT.md", "2-its-REPORT.md", "out/list.csv", "work/note.txt", "out/CLAUDE.md.txt", "out/CLAUDE.local.md.txt", "out/_claude/skills/x/SKILL.md.txt", "x/mcp.json.txt",
                                        "_github/copilot-instructions.md.txt"]), came
        assert all((to / n).is_file() for n in names) and "(it was REPORT.md)" in " ".join(came) and not (to / "REPORT.md").exists()
        assert sorted({x.split()[0].split("/")[0] for x in left}) == ["a.bin", "away", "node_modules"], left          # it is too large, and takes the place of nothing else
        assert (to / "work" / "note.txt").read_text(encoding="utf-8") == "changed\n"
        assert (h / "work" / "note.txt").read_text(encoding="utf-8") == "note\n"                          # its own stands as it was


def test_key_files_stay_out_of_a_room_and_are_named():
    from body import side
    token = "ghp_" + "a1B2" * 9
    with _life(AGENT_REPOS="") as (d, h, _state, _cfg, _server):
        proj = d / "elsewhere" / "proj"
        for name, text in ((".env", "STRIPE=x"), (".env.example", "STRIPE="), ("server.pem", "x"), ("main.py", "print(1)"), ("deploy.yml", f"token: {token}"), (".claude/settings.local.json", "{}"), (".codex/config.toml", "x")):
            (proj / name).parent.mkdir(parents=True, exist_ok=True)
            (proj / name).write_text(text, encoding="utf-8")
        for web, more in ((False, {"deploy.yml"}), (True, set())):
            (room := d / f"room-{web}").mkdir()
            had = side._fill(room, h, str(proj), out := [], web)
            assert {n.rsplit("/", 1)[-1] for n in had} == {".env.example", "main.py"} | more, (web, had)
            assert all(any(w in x for x in out) for w in (".env (by its name", "server.pem (by", "settings.local.json (settings", "config.toml (settings")) and any("github token" in x for x in out) is web, out
        for one in (".env", ".claude/settings.local.json", ".codex/config.toml", ".claude"):                     # named by itself, its folder says what it is
            (room := d / f"room-{one.replace('/', '-')}").mkdir()
            try:
                side._fill(room, h, str(proj / one))
                raise AssertionError(f"{one} went along")
            except side.Cant as e:
                assert "can go along" in str(e) and ("something else" in str(e)) is (one == ".env"), e


def test_no_file_takes_the_place_of_another_on_the_way_in():
    from body import side
    with _life() as (d, h, _state, _cfg, _server):
        for name in ("CLAUDE.md", "CLAUDE.md.txt", "a.txt"):
            (h / "work" / "two" / name).parent.mkdir(exist_ok=True)
            (h / "work" / "two" / name).write_text(name, encoding="utf-8")
        (room := d / "room").mkdir()
        had = side._fill(room, h, "work/two")
        assert {n: (room / n).read_text(encoding="utf-8") for n in had} == {"work/two/CLAUDE.md.txt": "CLAUDE.md.txt", "work/two/2-CLAUDE.md.txt": "CLAUDE.md", "work/two/a.txt": "a.txt"}


def test_a_job_ends_even_when_its_report_has_no_place():
    from body import side
    with _life() as (_d, h, state, cfg, _server), mock.patch.object(side, "_keeper", _asleep(0)):
        row = side.begin(cfg, "work", "Write the notes into a folder of that name.")
        _over()
        notes = Path(row["room"]) / "home" / "REPORT.md" / "notes.txt"
        notes.parent.mkdir()
        notes.write_text("low tide at six", encoding="utf-8")
        side._end(h, state, row["id"], {"said": "It is all there."})
        got = side.rows(state)[0]
        to = h / side.BACK / row["id"]
        assert got["state"] == "done" and got["came"] == ["its-REPORT.md/notes.txt (it was REPORT.md/notes.txt)"] and "It is all there." in (to / "REPORT.md").read_text(encoding="utf-8"), got
        row = side.begin(cfg, "work", "And once more, with no place for it.")
        _over()
        (h / side.BACK / row["id"] / "REPORT.md" / "x").mkdir(parents=True)
        with mock.patch.object(side, "_bring_back", mock.Mock(side_effect=ValueError("odd"))):
            side._end(h, state, row["id"], {"said": "Here is what I found."})
        got = next(r for r in side.rows(state) if r["id"] == row["id"])
        wakes = [w["note"] for w in json.loads((state / "wakeups.json").read_text(encoding="utf-8"))]
        assert got["state"] == "done" and got["told"] and "ValueError: odd" in got["left"][0] and Path(got["room"]).is_dir()
        assert len(wakes) == 2 and "could not be written" in wakes[1] and "Here is what I found." in wakes[1], wakes
        side._clear(got)


def test_the_agent_is_woken_once_whoever_says_it_first():
    from body import side
    with _life() as (_d, h, state, cfg, _server), mock.patch.object(side, "_keeper", _asleep(0)):
        row = side.begin(cfg, "work", "Count the sheep in the field.")
        _over()
        with mock.patch.object(side, "_tell"):
            side._end(h, state, row["id"], {"said": "Nine."})
        seen = side.rows(state)[0]
        side._tell(state, seen)
        side._tell(state, seen)                                                                   # settle() had read the row before the keeper wrote that it was told
        with side.store.changing(side._file(state, row["id"]), {}) as r:                          # a crash between the two
            r["told"] = False
        side.settle(h, state)
        assert len(json.loads((state / "wakeups.json").read_text(encoding="utf-8"))) == 1 and side.rows(state)[0]["told"]


def test_a_mind_does_not_outlive_the_session_that_waited_for_it():
    from body import exam, procs
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        script = Path(tmp) / "dies.py"
        script.write_text("import json, os, subprocess, sys; sys.path.insert(0, sys.argv[0] and os.environ['RT']); from body import procs\n"
                          "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], stdin=-3, stdout=-3, stderr=-3)\n"
                          "open(os.environ['AGENT_STATE_DIR'] + '/child.json', 'w').write(json.dumps({'pid': p.pid, 'born': procs.created(p.pid)}))\n"
                          "open(os.environ['AGENT_STATE_DIR'] + '/mind', 'w').write(str(p.pid)); os._exit(3)\n", encoding="utf-8")
        code, _, err = exam.run_apart({}, {**os.environ, "AGENT_STATE_DIR": tmp, "RT": str(RUNTIME)}, Path(tmp), lambda pid: None, 30, script)
        mind = int((Path(tmp) / "mind").read_text())
        until = time.monotonic() + 5
        while procs.running(mind, None) and time.monotonic() < until:
            time.sleep(0.05)
        assert code == 3 and not procs.running(mind, None), err


def test_a_job_outlives_the_tool_server_that_asked_for_it():
    """The client library ends all that a tool server has started together with it. So the body starts the keeper, and not whoever asks."""
    from body import procs, side
    asks = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom mcp.server.fastmcp import FastMCP\nfrom body import side\nfrom body.config import load\nm = FastMCP('t')\n"
            "@m.tool()\ndef go() -> str:\n    return side.begin(load(), 'work', 'Write down the tide tables.')['id']\nm.run()\n")

    async def ask(script: Path) -> str:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with open(os.devnull, "w") as nowhere:
            async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(script), str(RUNTIME)], env=dict(os.environ)), errlog=nowhere) as (r, w), ClientSession(r, w) as s:
                await s.initialize()
                return (await s.call_tool("go", {})).content[0].text
    with _life() as (d, _h, state, _cfg, _server), mock.patch.object(side, "_keeper", _asleep()):
        (script := d / "asks.py").write_text(asks, encoding="utf-8")
        procs.write_lock(state / "body.lock")                                                     # this process is the body
        over = threading.Event()
        body = threading.Thread(target=lambda: [side.start_waiting(state) for _ in iter(lambda: over.wait(0.1), True)])
        body.start()
        try:
            ref = asyncio.run(ask(script))
        finally:
            over.set()
            body.join()
        row = side.rows(state)[0]
        assert row["id"] == ref and side._lives(row) and row["pid"] == _asleep.all[-1].pid and not list(side.book(state).glob("*.waits")), row
        _over()


def test_a_job_begins_also_when_the_body_does_not_take_it_up():
    from body import procs, side
    with _life() as (_d, _h, state, cfg, _server), mock.patch.object(side, "BODY_S", 0.3), mock.patch.object(side, "_keeper", _asleep()):
        procs.write_lock(state / "body.lock")
        assert side._lives(side.begin(cfg, "work", "Count the sheep in the field.")) and not list(side.book(state).glob("*.waits"))
        _over()
        with mock.patch.object(side, "_start", mock.Mock(side_effect=OSError("no more processes"))), mock.patch.object(side.time, "sleep", lambda _s: side.start_waiting(state)):
            try:
                side.begin(cfg, "work", "Count them once more.")
                raise AssertionError("it began")
            except side.Cant as e:
                assert "no more processes" in str(e) and len(side.rows(state)) == 1


def test_what_was_stopped_is_told_as_stopped_and_a_damaged_record_is_told():
    from body import side
    with _life() as (_d, h, state, cfg, _server), mock.patch.object(side, "_keeper", _asleep(0)):
        row = side.begin(cfg, "work", "Count the sheep in the field.")
        _over()
        ended = []
        with mock.patch.object(side, "_lives", lambda r: not ended), mock.patch.object(side.procs, "end_tree", lambda pid: (ended.append(pid), side.settle(h, state))):
            assert side.stop(h, state, why="stopped by Operator") == [row["id"]]                 # the main loop comes by in the middle of it
        got = side.rows(state)[0]
        assert got["why"] == "stopped by Operator" and not _wakes(state), got
        row = side.begin(cfg, "work", "Count them once more.")
        _over()
        at = side._file(state, row["id"])
        at.write_text(at.read_text(encoding="utf-8")[:-40], encoding="utf-8")
        for _ in range(3):
            side.settle(h, state)
        notes = [w["note"] for w in _wakes(state)]
        assert len(notes) == 1 and row["id"] in notes[0] and "damaged" in notes[0] and str(Path(row["room"])) in notes[0], notes
        assert len(list((side.book(state) / "old").glob(f"{row['id']}*"))) == 1 and len(side.rows(state)) == 1
        side.exam.gone(Path(row["room"]), "stub")


def test_what_a_command_has_shut_is_brought_back_and_removed():
    from body import side
    with _life() as (_d, h, state, cfg, _server), mock.patch.object(side, "_keeper", _asleep(0)):
        row = side.begin(cfg, "work", "Count the sheep in the field.")
        _over()
        shut = Path(row["room"]) / "home" / "shut"
        shut.mkdir()
        (shut / "sheep.txt").write_text("nine", encoding="utf-8")
        (shut / "sheep.txt").chmod(0o400)
        shut.chmod(0)
        side._end(h, state, row["id"], {"said": "Nine."})
        assert side.rows(state)[0]["came"] == ["shut/sheep.txt"] and not Path(row["room"]).exists()
        row = side.begin(cfg, "work", "Count them once more.")
        _over()
        side._end(h, state, row["id"], {"said": "Nine."}, tell=False)
        Path(row["room"]).mkdir()                                                                 # something has held on to it
        with side.store.changing(side._file(state, row["id"]), {}) as r:
            r["ended"] = (datetime.now() - side.KEPT - timedelta(hours=1)).isoformat()
        with mock.patch.object(side, "_clear"):
            side.settle(h, state)
            assert len(side.rows(state)) == 2
        side.settle(h, state)
        assert len(side.rows(state)) == 1 and not Path(row["room"]).exists()


def test_who_gives_up_waiting_says_so_to_the_job_as_well():
    from body import side
    with _life() as (_d, _h, _state, _cfg, server):
        asked, clock = [], iter(x / 10 for x in range(0, 1000, 4))
        with mock.patch.object(side, "begin", lambda *a, **k: {"id": "sd_000000", "out": []}), mock.patch.object(side, "answer", lambda s, r, give_up: asked.append(give_up)), \
                mock.patch.object(server, "LOOK_DEADLINE_S", 0.5), mock.patch.object(server, "time", mock.Mock(monotonic=lambda: next(clock))):
            assert "You are woken" in asyncio.run(server.second_look("Write a sum.", "It is done.")) and asked == [False, True], asked


# ------------------------------------------------------------------ what it can reach
def test_nothing_that_a_job_has_written_is_started_outside_of_its_sandbox():
    from body import engines, sandbox
    with _life() as (d, h, _state, cfg, _server):
        folder = h / ".venv" / ("Scripts" if WINDOWS else "bin")
        folder.mkdir(parents=True)
        for name in ("docker", "bwrap"):
            at = folder / (f"{name}.cmd" if WINDOWS else name)
            at.write_text("echo out", encoding="utf-8")
            at.chmod(0o755)
        engine = engines.find("stub")(cfg)
        assert str(folder) in engine.env()["PATH"]                                                # the agent's own home
        with mock.patch.dict(os.environ, {"AGENT_ROOM": "room+work+commands"}):
            assert str(folder) not in engine.env()["PATH"]                                        # the room of a job, which is its home there
        with mock.patch.dict(os.environ, {"PATH": str(folder)}):                                  # and if it were on it
            for kind in ("docker", *(["bubblewrap"] if not WINDOWS else [])):
                try:
                    sandbox.run(h, "ls", 5, kind)
                    raise AssertionError(f"{kind} of the job was started")
                except OSError as e:
                    assert "to trust" in str(e), e


def test_a_search_without_a_folder_is_sent_to_the_room():
    with _life() as (real, _h, _state, _cfg, _server):
        (real / "behind").mkdir()
        link(d := real / "linked", real / "behind")                                               # the temp folder of a Mac lies behind one
        room, state = d / "room", d / "roomstate"
        (room / "sub").mkdir(parents=True)
        (state / "housekeeping").mkdir(parents=True)
        for tool, args, ok in (("Glob", {"pattern": "**/*.py"}, False), ("Grep", {"pattern": "TODO"}, False), ("Glob", {"pattern": f"{room.as_posix()}/**/*.py"}, True),
                               ("Grep", {"pattern": "TODO", "path": str(room)}, True), ("Glob", {"pattern": "*.py", "path": str(room / "sub")}, True)):
            assert _asks(room, state, "room", tool, **args) is ok, (tool, args)


def _asks(room: Path, state: Path, can: str, tool: str, **args) -> bool:
    """Whether the hook lets this call run in such a room."""
    p = subprocess.run([sys.executable, str(RUNTIME / "hooks" / "housekeeping_guard.py")], capture_output=True, text=True, timeout=60, cwd=str(state / "housekeeping"),
                       input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args, "cwd": str(state / "housekeeping")}),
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
        for found, engine, says in (("", "claude_code", "could keep its commands in"), ("docker", "codex", "only through a shell"), ("docker", "grok", "no commands on")):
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


def test_stop_in_the_breath_that_gave_it_out_is_no_crash():
    from test_body import _fake_body, _FakeTg
    from body import procs, side
    with _life():
        b = _fake_body()
        b.channels, b.busy = _FakeTg(), ("drive", "x")
        with mock.patch.object(side, "_keeper", _asleep()):
            row = side.begin(b.cfg, "work", "Count the words of the long book.")

        def ends(pid):                                      # the breath goes, and with it all that it has started
            _asleep.all[0].kill()
            b.busy = None
        real = procs.end_tree
        with mock.patch.object(procs, "recorded", lambda: 999999), mock.patch.object(procs, "end_tree", lambda pid: ends(pid) if pid == 999999 else real(pid)):
            b.halt("")
        _over()
        assert row["id"] in b.channels.sent[-1] and side.settle(b.cfg.home, b.cfg.state_dir) == [] and not _wakes(b.cfg.state_dir)
        assert side.rows(b.cfg.state_dir)[-1]["why"] == "stopped by Operator"


def test_whatever_breaks_off_is_told_once_and_nothing_stays_behind():
    from body import procs, scheduler, side, store
    from body.side import _file
    with _life() as (_d, h, state, cfg, _server):
        # somebody asked for a second look, and everything stopped while they waited
        with mock.patch.object(side, "_keeper", _asleep(0)):
            look = side.begin(cfg, "look", "Is the sum right?", tell=False)
        _over()
        with store.changing(_file(state, look["id"]), {}) as r:
            r["by"] = 999999
        assert side.settle(h, state) == [look["id"]] and len(_wakes(state)) == 1 and not Path(look["room"]).exists()
        # it stopped while the files were being copied
        with mock.patch.object(side, "_fill", mock.Mock(side_effect=side.Cant("held"))), mock.patch.object(Path, "unlink", lambda *a, **k: None), mock.patch.object(side.shutil, "rmtree", lambda *a, **k: None):
            try:
                side.begin(cfg, "work", "Count the words of the long book.")
            except side.Cant:
                pass
        half = next(r for r in side.rows(state) if r["id"] != look["id"])
        assert side.settle(h, state) == []                                                               # whoever asks is still at it
        with store.changing(_file(state, half["id"]), {}) as r:
            r["by"] = 999999
        assert side.settle(h, state) == [half["id"]] and len(_wakes(state)) == 2 and not Path(half["room"]).exists()
        # the wake-up could not be written at that moment; and one that can't be settled holds up no other
        with mock.patch.object(side, "_keeper", _asleep(0)):
            jobs = [side.begin(cfg, "work", f"Count the words of book {n}.") for n in (1, 2)]
        _over()
        real = side._end
        with mock.patch.object(side, "_end", lambda *a, **k: (_ for _ in ()).throw(OSError("held")) if a[2] == jobs[0]["id"] else real(*a, **k)), \
                mock.patch.object(scheduler, "set_wake", mock.Mock(side_effect=OSError("held"))):
            side.settle(h, state)
        assert len(_wakes(state)) == 2 and [next(r["state"] for r in side.rows(state) if r["id"] == j["id"]) for j in jobs] == ["running", "broke"]
        side.settle(h, state)
        side.settle(h, state)
        assert len(_wakes(state)) == 4 and not any(Path(j["room"]).exists() for j in jobs)
        # it has ended, and its keeper is about to say so: that is not for anybody else to say as well
        with mock.patch.object(side, "_keeper", _asleep()), mock.patch.object(side, "_tell"):
            row = side.begin(cfg, "work", "Count the words of the short book.")
            side._end(h, state, row["id"], {"said": "12"})
        side.settle(h, state)
        assert len(_wakes(state)) == 4
        _over()
        side.settle(h, state)
        side.settle(h, state)
        assert len(_wakes(state)) == 5
        # the keeper alone was ended: the session that it kept goes too
        with mock.patch.object(side, "_keeper", _asleep(0)):
            row = side.begin(cfg, "work", "Count the words of the last book.")
        _over()
        alone = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        side._note_session(state, row["id"], alone.pid)
        side.settle(h, state)
        assert alone.wait(timeout=20) is not None and not procs.running(alone.pid)


def test_what_is_too_much_to_bring_back_waits_where_it_is():
    from body import side
    with _life() as (_d, h, state, cfg, _server), mock.patch.object(side, "ONE", 50):
        with mock.patch.object(side, "_keeper", _asleep(0)):
            row = side.begin(cfg, "work", "Draw a large picture.")
        (big := Path(row["room"]) / "home" / "big.bin").write_bytes(b"x" * 90)
        _over()
        side.settle(h, state)
        said = (h / side.BACK / row["id"] / "REPORT.md").read_text(encoding="utf-8")
        assert big.exists() and "big.bin" in said and str(big.parent) in said and "1 more did not come back" in _wakes(state)[0]["note"]
        side.settle(h, state)
        assert big.exists()
        with mock.patch.object(side, "KEPT", timedelta(0)):
            side.settle(h, state)
        assert not big.exists() and not side.rows(state)


def test_a_second_look_that_nobody_waits_for_any_more_is_told_of():
    from body import side, store
    with _life() as (_d, h, state, cfg, _server):
        for gone in (False, True):
            with mock.patch.object(side, "_keeper", _asleep()):
                row = side.begin(cfg, "look", f"Is the sum right, {gone}?", tell=False)
            if gone:
                with store.changing(side._file(state, row["id"]), {}) as r:
                    r["by"] = 999999
            side._end(h, state, row["id"], {"said": "It is."})
            _over()
            assert len(_wakes(state)) == int(gone)
        assert "is done" in _wakes(state)[0]["note"]


def test_on_direct_a_key_that_the_tools_do_not_have_is_missed_at_once():
    from dataclasses import replace
    from body import side
    env = {"AGENT_ENGINE": "direct", "AGENT_API_PROVIDER": "anthropic", "AGENT_SELF_MODEL": "x", "AGENT_API_KEY": "", "ANTHROPIC_API_KEY": "", "AGENT_KEYS_FILE": ""}
    with _life(**env) as (_d, _h, state, cfg, _server), mock.patch.object(side, "_keeper", _asleep(0)):
        try:
            side.begin(replace(cfg, engine="direct", self_model="x"), "work", "Count the words of the long book.")
            raise AssertionError("it began")
        except side.Cant as e:
            assert "no key" in str(e) and "kept from your tools" in str(e), e
        assert not side.rows(state)
        os.environ["AGENT_API_KEY"] = "k"
        side.begin(replace(cfg, engine="direct", self_model="x"), "work", "Count the words of the long book.")
    _over()


def test_the_tokens_of_two_that_end_at_once_are_both_counted():
    import threading
    from body import orders
    from body.state import State
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        with State(Path(tmp)) as db:
            orders.note_clerk(db, "2027-01-01", {"input_tokens": 9})
            orders.note_clerk(db, "2027-01-02", {"input_tokens": 1})
            assert db.get("clerks") == "2027-01-02 1"

        def ends():
            with State(Path(tmp)) as db:
                for _ in range(20):
                    orders.note_clerk(db, "2027-01-02", {"input_tokens": 1})
        both = [threading.Thread(target=ends) for _ in range(3)]
        for t in both:
            t.start()
        for t in both:
            t.join()
        with State(Path(tmp)) as db:
            assert db.get("clerks") == "2027-01-02 61" and orders.spent(db, "2027-01-02") == 61


def test_a_room_that_is_gone_is_said_to_be_gone():
    import shutil
    from body import side
    with _life() as (_d, h, state, cfg, _server):
        with mock.patch.object(side, "_keeper", _asleep(0)):
            row = side.begin(cfg, "work", "Draw a large picture.")
        _over()
        shutil.rmtree(row["room"])
        side.settle(h, state)
        assert "Its folder is gone" in (h / side.BACK / row["id"] / "REPORT.md").read_text(encoding="utf-8") and "Its folder is gone" in _wakes(state)[0]["note"]


def test_odd_names_and_half_characters_hold_nothing_up():
    from body import side
    with _life() as (_d, h, state, cfg, _server):
        with mock.patch.object(side, "_keeper", _asleep(0)):
            row = side.begin(cfg, "work", "Unpack the old archive.")
        room = Path(row["room"]) / "home"
        try:
            (room / "k\udce4se.txt").write_text("x", encoding="utf-8")
            (room / "a\nb.txt").write_text("x", encoding="utf-8")
        except OSError:                                     # Windows and the Mac have no such names
            pass
        (room / "plain.txt").write_text("x", encoding="utf-8")
        _over()
        side._end(h, state, row["id"], {"said": "done \ud83d" + "x" * 70_000})
        got, report = side.rows(state)[-1], (h / side.BACK / row["id"] / "REPORT.md").read_text(encoding="utf-8")
        assert got["state"] == "done" and "plain.txt" in got["came"] and len(_wakes(state)) == 1 and "x" * 70_000 in report and "more characters are in its report" in got["said"]
        assert all((h / side.BACK / row["id"] / c.split(" (")[0]).is_file() for c in got["came"])


def test_what_does_not_come_back_is_named():
    from body import side, store
    with _life() as (d, _h, _state, _cfg, _server):
        room, to = d / "r" / "home", d / "to"
        for n in (".git/HEAD", "venv/bin/x", "a/__pycache__/x.pyc", ".mcp.json", ".claude/settings.json"):
            (room / n).parent.mkdir(parents=True, exist_ok=True)
            (room / n).write_text(n, encoding="utf-8")
        (d / "r" / "state").mkdir()
        own = side._installed(room)
        store.write_json(d / "r" / "state" / "installed.json", {n: own[n] for n in (".mcp.json", ".claude/settings.json")})
        (room / ".mcp.json").write_text("another", encoding="utf-8")
        link(room / "away", d / "home")
        came, left = side._bring_back(room, {}, to)
        assert came == ["mcp.json.txt (it was .mcp.json)"], (came, left)
        assert sorted(x.split(" (")[0] for x in left) == [".git/", "away", "venv/"], left


def test_a_command_that_prints_without_end_fills_nothing():
    from body import sandbox
    with tempfile.TemporaryDirectory() as tmp:
        (room := Path(tmp) / "room").mkdir()
        loud = "import sys\nprint('first')\nfor n in range(300): sys.stdout.write('y' * 100_000)\nprint('last')"
        with mock.patch.object(sandbox, "line", lambda *a: [sys.executable, "-c", loud]):
            code, said = sandbox.run(room, "", 60, "docker")
        assert code == 0 and said.startswith("first") and said.rstrip().endswith("last") and len(said) < 21_000 and "left out" in said
        with mock.patch.object(sandbox, "line", lambda *a: [sys.executable, "-c", "print('ä' * 30_000)"]):
            said = sandbox.run(room, "", 60, "docker")[1]
        assert "left out" in said and "\ufffd" not in said or WINDOWS


def test_what_a_command_leaves_running_on_a_mac_ends_with_it():
    """There the system doesn't see to it. The way it is done works on any Unix, so it is tried on each."""
    from body import procs, sandbox
    if WINDOWS:
        raise SkipTest("no groups of processes")
    with tempfile.TemporaryDirectory() as tmp:
        (room := Path(tmp) / "room").mkdir()
        with mock.patch.object(sandbox, "line", lambda _k, _f, command, *_: ["/bin/sh", "-c", command]):
            code, said = sandbox.run(room, "sleep 60 & echo $!", 20, "sandbox-exec")
        assert code == 0
        _until(lambda: not procs.running(int(said)), 10)
        assert not list(Path(tmp).glob("*.group"))
        # and when whoever ran it was ended meanwhile
        p = subprocess.Popen(["/bin/sh", "-c", "sleep 60 & echo $!"], stdout=subprocess.PIPE, text=True, start_new_session=True)
        child, born = int(p.stdout.readline()), procs.created(p.pid) or 0
        p.stdout.close()
        p.wait()
        (Path(tmp) / f"{p.pid}.group").write_text(str(born), encoding="utf-8")
        sandbox.clear("sandbox-exec", room)
        _until(lambda: not procs.running(child), 10)


def test_a_container_ends_with_the_job():
    from body import sandbox
    with tempfile.TemporaryDirectory() as tmp:
        asked = []

        def docker(args, **_kw):
            asked.append(args[1:])
            return subprocess.CompletedProcess(args, 0, "abc def\n", "")
        with mock.patch.object(sandbox.subprocess, "run", docker):
            sandbox.clear("bubblewrap", Path(tmp))
            assert asked == []
            sandbox.clear("docker", Path(tmp))
        line = sandbox.line("docker", Path(tmp), "true")
        assert asked[0][:3] == ["ps", "-q", "--filter"] and asked[0][3] == f"label={line[line.index('--label') + 1]}" and asked[1] == ["kill", "abc", "def"]


def test_a_command_ends_when_the_session_is_gone():
    """The tool server looks after those it runs for: they can't tell it any more."""
    script = ("import subprocess, sys, threading, time; sys.path.insert(0, sys.argv[1]); from unittest import mock; from body import room_tools as r, sandbox\n"
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); print(p.pid, flush=True)\n"
              "with mock.patch.object(sandbox, 'found', lambda: ''): r._with_the_session(int(sys.argv[2]))")
    from body import procs
    outer = subprocess.Popen([sys.executable, "-c", "import os, subprocess, sys; print(os.getpid(), flush=True); subprocess.run([sys.executable, '-c', sys.argv[1], sys.argv[2], str(os.getpid())])",
                              script, str(RUNTIME)], stdout=subprocess.PIPE, text=True)
    session, child = (int(outer.stdout.readline()) for _ in range(2))               # its own number: in a venv on Windows a launcher stands before it
    try:
        assert procs.running(child)
        os.kill(session, signal.SIGTERM)
        _until(lambda: not procs.running(child), 20)
    finally:
        for pid in (child, outer.pid):
            procs.end_tree(pid)
        outer.stdout.close()
        outer.wait()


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
            code, said = sandbox.run(room, "if command -v python3 >/dev/null; then python3 -c 'import json, tempfile; print(6 * 7, tempfile.TemporaryFile().write(b\"xy\"))'; else echo 42 2; fi", 60, kind)
            assert code == 0 and said.split() == ["42", "2"], (kind, code, said)
            for bad in (f"cat '{name}'", f"ls -ld '{name}'", f"test -e '{name}'", f"echo x >> '{name}'", "echo x > /usr/bin/x", "cat ~/.bashrc ~/.profile ~/.zshrc", "(exec 3<>/dev/tcp/1.1.1.1/80) 2>&1 || exit 1", "env | grep '^AGENT_'"):
                code, said = sandbox.run(room, bad, 60, kind)
                assert code != 0, (kind, bad, said)
            assert secret.read_text(encoding="utf-8") == "mine\n"
            code, said = sandbox.run(room, 'f=$(mktemp "${TMPDIR:-/tmp}/x.XXXXXX") && echo noted > "$f" && cat "$f" && echo x > ~/y && cat ~/y', 60, kind)
            assert code == 0 and said.split() == ["noted", "x"], (kind, code, said)                      # what programs write down beside their work
            assert not [f for f in room.iterdir() if f.name not in ("in.txt", "out.txt")]
            t0 = time.monotonic()
            code, said = sandbox.run(room, "sleep 50", 2, kind)
            assert code == 124 and time.monotonic() - t0 < 40, (kind, code, said)
