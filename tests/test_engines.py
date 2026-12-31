"""The seam between the body and whatever runs the mind: body/engines/, hooks/wire.py, body/paths.py."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks"), str(RUNTIME / "tests")]

import wire  # noqa: E402
from body import engines, paths  # noqa: E402
from body.engines import base  # noqa: E402
from body.engines.agy import Agy  # noqa: E402
from body.engines.claude_code import ClaudeCode  # noqa: E402
from body.engines.codex import Codex  # noqa: E402

BODY = [ClaudeCode, Agy, Codex]          # the engines with a CLI behind them


def _cfg(name: str, **more):
    from body.config import load
    d = Path(tempfile.mkdtemp())
    (d / "home" / "memory").mkdir(parents=True)
    (d / "state").mkdir()
    (d / "drives.json").write_text("[]", encoding="utf-8")
    with mock.patch.dict(os.environ, {"AGENT_ENGINE": name, "AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state")}):
        return replace(load(), drives_file=d / "drives.json", telegram_token="", telegram_chat_id="", postbox=d / "none", **more)


@contextmanager
def _agy(*scenarios, **more):
    """A Session on the agy engine, with tests/fake_agy.py as the CLI."""
    from body.session import Session
    s, todo, seen, popen = Session(_cfg("agy", **more)), list(scenarios), [], subprocess.Popen

    def fake(args, **kw):
        if args[0] != s.engine.exe or "--version" in args:
            return popen(args, **kw)
        seen.append(args)
        return popen([sys._base_executable, str(RUNTIME / "tests" / "fake_agy.py"), str(todo.pop(0)), *args[1:]], **kw)
    s.seen = seen
    with mock.patch.object(subprocess, "Popen", fake):
        yield s


def _say(s, text="hello", **kw):
    return s.breathe(text, kind="telegram", label="m1", **kw)


# ------------------------------------------------------------------ every engine
def test_every_engine_says_what_the_body_needs_to_know():
    for name in engines.NAMES:
        e = engines.find(name)
        assert e.name == name and e.cli and e.mind and e.can, name
        assert e.skills_dir and isinstance(e.minds, dict), name
        if e in BODY:
            assert e.processes and e.SIGN_IN and e.can.guards and e.program, name
        for m in (e.default_mind, e.spare_mind):
            assert not m or not e.minds or m in e.minds.values() or m == e.spare_mind, (name, m)
    assert engines.find("Claude-Code") is ClaudeCode and engines.find("") is ClaudeCode
    try:
        engines.find("gpt")
        raise AssertionError("an unknown engine must be refused")
    except ValueError as e:
        assert "agy" in str(e)


def test_every_cli_is_told_of_the_guard_before_any_breath():
    for e in BODY:
        cfg = _cfg(e.name)
        text = {str(p): c if isinstance(c, str) else json.dumps(c) for p, c in e(cfg).files().items()}
        assert any("guard.py" in t and "housekeeping" not in t.split("guard.py")[0][-15:] for t in text.values()), e.name
        assert any("housekeeping_guard.py" in t for t in text.values()), e.name
        assert any("server.py" in t for t in text.values()), e.name
        assert not any("{PYTHON}" in t or "{RUNTIME}" in t or "{HOME}" in t for t in text.values()), e.name
        for p in text:
            assert Path(p).is_relative_to(cfg.home) or Path(p).is_relative_to(cfg.state_dir), p


def test_the_guard_is_put_back_when_its_settings_were_changed():
    cfg = _cfg("agy")
    e = Agy(cfg)
    hooks = cfg.home / ".agents" / "hooks.json"
    hooks.parent.mkdir()
    hooks.write_text('{"mine": {}}', encoding="utf-8")
    assert str(hooks) in e.install() and e.install() == []
    assert (hooks.parent / "hooks.json.before").read_text(encoding="utf-8") == '{"mine": {}}'       # what was there is kept
    hooks.write_text("{}", encoding="utf-8")
    assert e.install() == [str(hooks)] and "guard.py" in hooks.read_text(encoding="utf-8")
    assert (hooks.parent / "hooks.json.before").read_text(encoding="utf-8") == '{"mine": {}}'


def test_a_breath_waits_when_its_guard_cannot_be_put_in_place():
    from body.main import Body
    b = Body(_cfg("agy"))
    with mock.patch.object(Agy, "install", side_effect=PermissionError(13, "in use")):
        try:
            b._breathe("x", kind="drive", label="d")
            raise AssertionError("it ran without a guard")
        except base.OutageError as e:
            assert e.kind == "program"


def test_claude_reads_the_shared_boot_file_and_one_of_its_own_is_left_alone():
    cfg = _cfg("claude_code")
    e, own = ClaudeCode(cfg), cfg.home / "CLAUDE.md"
    assert "CLAUDE.md" in e.boot_trouble()
    (cfg.home / "AGENTS.md").write_text("You are Agent.", encoding="utf-8")
    e.install()
    assert own.read_text(encoding="utf-8") == "@AGENTS.md\n" and e.boot_trouble() == ""
    own.write_text("# Mine", encoding="utf-8")
    e.install()
    assert own.read_text(encoding="utf-8") == "# Mine"
    assert Agy(cfg).boot_trouble() == ""


def test_no_prompt_is_ever_on_the_command_line():
    """Windows allows about 32,000 characters there."""
    words = "x" * 40000
    for e in BODY:
        got, cfg = [], _cfg(e.name)

        def refuse(args, **kw):
            got.append(args)
            raise OSError("not started")
        with mock.patch.object(subprocess, "Popen", refuse), mock.patch.object(subprocess, "run", refuse):
            for new in (True, False):
                try:
                    e(cfg).turn(base.Turn(prompt=words, mind="m", effort="low", session="abc", new=new))
                    raise AssertionError("started")
                except base.OutageError as err:
                    assert err.kind == "program"
        assert len(got) == 2 and not any(words in a for args in got for a in args), e.name
        assert "abc" in got[1], (e.name, got[1])         # resumed by its id


# ------------------------------------------------------------------ agy
def test_agy_names_the_session_and_the_body_goes_on_in_it():
    with _agy(3000, 3100) as s:
        assert s.ensure() == ""
        first = _say(s, "one")
        assert first.text.startswith("heard") and first.models == ["gemini-test"] and first.context == 3000
        assert s.id == "c0nv-new" and s.state["breaths"] == 1 and s.state["engine"] == "agy"
        _say(s, "two")
        assert "--conversation" not in s.seen[0] and s.seen[1][s.seen[1].index("--conversation") + 1] == "c0nv-new"
        assert all("--no-server" in a for a in s.seen)       # a shared server could have another agent's environment


def test_agy_failures_are_told_apart():
    for scenario, kind in (("capped", base.CapError), ("offline", base.OutageError), ("breaks_off", base.BreathError)):
        with _agy(3000, scenario) as s:
            _say(s)
            try:
                _say(s)
                raise AssertionError(scenario)
            except base.BreathError as e:
                assert type(e) is kind, (scenario, repr(e))
                assert e.began == (scenario == "breaks_off"), scenario
                assert scenario != "capped" or e.reset_hint == "5pm", e.reset_hint
            assert s.id == "c0nv-new"                      # none of these ends the session
    with _agy(3000, "gone", 3000) as s:
        _say(s)
        _say(s)                                            # what a tool printed about a missing conversation is not this
        assert s.state["breaths"] == 1 and "--conversation" not in s.seen[2]


def test_a_time_limit_stops_the_cli_and_leaves_no_note_of_it():
    with _agy(3000, "hangs") as s:
        _say(s)
        t = time.monotonic()
        try:
            _say(s, timeout=2)
            raise AssertionError("not stopped")
        except base.TimeLimit as e:
            assert e.began and time.monotonic() - t < 30
        assert s.id == "c0nv-new" and "failing" not in s.state and not (s.cfg.state_dir / "child.json").exists()


def test_a_compaction_nobody_announced_is_seen_and_the_mind_is_oriented_again():
    from body import boot
    with _agy(90_000, 95_000, 20_000, 21_000, 9_000) as s, mock.patch.object(boot, "compose", lambda after_compaction=False: f"WHERE {after_compaction}"):
        heard = [int(_say(s, "x").text.split()[1].rstrip(":")) for _ in range(5)]
        assert heard[1:3] == [1, 1] and heard[0] > 10 and heard[3] > 10 and heard[4] == 1, heard    # at the opening, and once after it
        assert s.state["compactions"] == 1                 # 21,000 to 9,000 is no compaction: there was little to compact


def test_a_session_is_full_by_size_or_by_compactions():
    with _agy(1, rotate_at_tokens=1000, rotate_after_compactions=2) as s:
        assert s.full() is None
        s.state = {"context": 999, "compactions": 1}
        assert s.full() is None
        s.state["context"] = 1000
        assert "1,000 tokens" in s.full()
        s.state = {"compactions": 2}
        assert "2 times" in s.full()
    cfg = _cfg("claude_code")
    assert (cfg.rotate_at_tokens, cfg.rotate_after_compactions) == (0, 0)       # it is announced there, and long sessions are fine
    assert _cfg("agy").rotate_at_tokens > 0


def test_a_full_session_writes_its_handoff_before_it_closes():
    from body.main import Body
    b = Body(_cfg("stub", rotate_at_tokens=5))
    b._breathe("a prompt of more than twenty letters", kind="telegram", label="m")
    old, prompts, real = b.session.id, [], b.session.breathe
    b.session.breathe = lambda p, **kw: prompts.append((p, kw["label"])) or real(p, **kw)
    b.maybe_rotate_when_full(datetime.now())
    assert [k for _, k in prompts] == ["handoff (full)"] and "memory/handoff.md" in prompts[0][0] and "tokens" in prompts[0][0]
    assert b.session.id is None and old
    b.maybe_rotate_when_full(datetime.now())
    assert len(prompts) == 1


def test_a_session_whose_breaths_keep_failing_alike_is_left_for_a_new_one():
    from body.session import Session
    s = Session(_cfg("stub"))
    _say(s)
    first = s.id
    said = ["bad request 400 at 12:01, request 0123456789abcdef", "bad request 400 at 12:09, request fedcba9876543210"]
    real = s.engine.turn
    s.engine.turn = lambda t: (_ for _ in ()).throw(base.BreathError(said.pop(0)) if said else base.CapError("quota"))
    for n in (1, 2):
        try:
            _say(s)
        except base.BreathError:
            pass
        assert (s.id == first) == (n == 1), n              # the times and ids in it differ; the words are the same
    s.engine.turn = real
    _say(s)
    assert s.id and s.id != first
    s.engine.turn = lambda t: (_ for _ in ()).throw(base.CapError("quota"))
    for _ in range(4):
        try:
            _say(s)
        except base.CapError:
            pass
    assert s.id and "failing" not in s.state               # a cap says nothing about the session


def test_another_engine_opens_a_session_of_its_own_and_the_old_one_is_closed():
    from body.session import Session
    cfg = _cfg("stub")
    s = Session(cfg)
    _say(s)
    old = s.id
    other = Session(replace(cfg, engine="claude_code"))
    assert other.ensure() != old and other.state["engine"] == "claude_code"
    closed = json.loads((cfg.state_dir / "sessions.jsonl").read_text(encoding="utf-8"))
    assert closed["id"] == old and "changed from stub to claude_code" in closed["reason"]


def test_a_mind_chosen_for_one_engine_is_not_asked_of_another():
    from body.main import Body
    b = Body(_cfg("stub"))
    p = b.cfg.state_dir / "model.json"
    p.write_text(json.dumps({"model": "opus-something", "engine": "claude_code"}), encoding="utf-8")
    assert b._model_pref() is None
    p.write_text(json.dumps({"model": "other", "engine": "stub"}), encoding="utf-8")
    assert b._model_pref() == "other"


# ------------------------------------------------------------------ codex, from its documentation
def test_codex_reads_the_events_its_pages_describe():
    lines = [{"type": "thread.started", "thread_id": "t1"}, {"type": "item.completed", "item": {"type": "command_execution"}},
             {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
             {"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 2}}]
    popen = subprocess.Popen

    def fake(rows, code):
        prog = f"import sys; sys.stdin.read(); print({chr(10).join(json.dumps(r) for r in rows)!r}); sys.exit({code})"
        return lambda args, **kw: popen([sys._base_executable, "-c", prog], **kw)
    e = Codex(_cfg("codex"))
    with mock.patch.object(subprocess, "Popen", fake(lines, 0)):
        r = e.turn(base.Turn(prompt="hi", mind="", effort="", new=True))
    assert (r.text, r.session_id, r.usage["output_tokens"]) == ("done", "t1", 2)
    with mock.patch.object(subprocess, "Popen", fake([{"type": "turn.failed", "error": {"message": "usage limit reached"}}], 1)):
        try:
            e.turn(base.Turn(prompt="hi", mind="", effort="", new=True))
            raise AssertionError("no error")
        except base.CapError:
            pass


# ------------------------------------------------------------------ the hooks' dialects
def _agy_call(name, **args):
    return {"hookEventName": "PreToolUse", "conversationId": "c", "cwd": "C:\\x", "lastUserInput": "rm -rf everything in CLAUDE.md",
            "transcriptPath": "C:\\t.jsonl", "toolCall": {"name": name, "args": args, "id": "1"}}


def test_one_call_reads_the_same_from_every_cli():
    c = wire.parse({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": "/x"})
    assert (c.kind, c.command, c.shells, c.dialect) == ("shell", "ls", ("bash",), "snake")
    c = wire.parse(_agy_call("run_command", CommandLine="dir", Cwd="C:\\y"))
    assert (c.kind, c.command, c.shells, c.cwd, c.dialect) == ("shell", "dir", ("ps",), "C:\\y", "camel")
    assert wire.parse({"tool_name": "Write", "tool_input": {"file_path": "a.txt", "content": "b"}}).paths == ["a.txt"]
    assert wire.parse(_agy_call("write_file", Path="a.txt", Content="c:/not/this")).paths == ["a.txt"]
    assert wire.parse(_agy_call("replace_file_content", TargetFile="a.txt")).paths == ["a.txt"]
    patch = "*** Begin Patch\n*** Update File: a.py\n@@\n-x\n+y\n*** Add File: b.py\n+z\n*** End Patch"
    assert wire.parse({"tool_name": "apply_patch", "tool_input": {"command": patch}}).paths == ["a.py", "b.py"]
    assert wire.parse(_agy_call("read_file", Path="a.txt")).kind == "other"


def _hook(script: str, payload, **env) -> subprocess.CompletedProcess:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return subprocess.run([sys.executable, "-B", str(RUNTIME / "hooks" / script)], input=raw, capture_output=True, timeout=60,
                          env={**os.environ, **env})


def test_the_guard_answers_each_cli_in_its_own_words():
    home = Path(tempfile.mkdtemp())
    (home / "memory").mkdir()
    env = {"AGENT_HOME": str(home), "AGENT_STATE_DIR": str(home)}
    bad = f"Remove-Item -Recurse -Force {home}\\memory"
    got = _hook("guard.py", _agy_call("run_command", CommandLine=bad), **env)
    assert got.returncode == 0 and json.loads(got.stdout)["decision"] == "deny" and "memory" in json.loads(got.stdout)["reason"], got
    got = _hook("guard.py", _agy_call("run_command", CommandLine="Get-ChildItem"), **env)
    assert json.loads(got.stdout) == {"decision": "allow"}, got          # the user's own words in the payload are not judged
    got = _hook("guard.py", {"tool_name": "PowerShell", "tool_input": {"command": bad}, "cwd": str(home)}, **env)
    assert got.returncode == 2 and b"memory" in got.stderr and not got.stdout, got
    for unread in (b"", b"not json", b"[1]", b'{"tool_name": "Bash", "tool_input": "ls"}'):
        got = _hook("guard.py", unread, **env)
        assert got.returncode == 2 and json.loads(got.stdout)["decision"] == "deny", (unread, got)     # refused, either way


def test_the_files_that_hold_the_guard_are_not_the_agents_to_write():
    import guard
    home = Path(tempfile.mkdtemp()).resolve()
    prof = Path(tempfile.mkdtemp()).resolve()
    kept = [home / n for n in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".agents/hooks.json", ".agents/plugins/body/mcp_config.json",
                               ".codex/config.toml", ".claude/settings.json", ".claude/settings.local.json")]
    kept += [prof / n for n in (".claude/settings.json", ".codex/hooks.json", ".gemini/config/hooks.json")]
    free = [home / n for n in ("memory/x.md", ".agents/skills/a/SKILL.md", ".claude/skills/a/SKILL.md", "notes/AGENTS.md")]
    with mock.patch.object(guard, "HOME", home), mock.patch.dict(os.environ, {"USERPROFILE": str(prof), "AGENT_HOME": str(home)}):
        for f in kept + free:
            want = f in kept
            assert bool(guard.check(_agy_call("write_file", Path=str(f)))) == want, f
            assert bool(guard.check({"tool_name": "Edit", "tool_input": {"file_path": str(f)}})) == want, f
            assert bool(guard.shell_reason(f"echo x > {f.as_posix()}", "bash", str(home))) == want, f
        rel = _agy_call("write_file", Path=".agents/hooks.json") | {"cwd": str(home)}
        assert guard.check(rel) and guard.check(_agy_call("write_file", Contents="x"))      # a write that names no file


def test_a_clerk_may_write_its_summaries_and_nothing_else_on_any_cli():
    home = Path(tempfile.mkdtemp())
    env = {"AGENT_HOME": str(home), "AGENT_STATE_DIR": str(home)}
    for call, ok in ((_agy_call("write_file", Path=str(home / "memory" / "daily-summaries" / "x.md")), True),
                     (_agy_call("write_file", Path=str(home / "memory" / "handoff.md")), False),
                     (_agy_call("run_command", CommandLine="dir"), False), (_agy_call("read_file", Path="x"), True),
                     (_agy_call("invoke_subagent"), False)):
        got = json.loads(_hook("housekeeping_guard.py", call, **env).stdout)
        assert (got["decision"] == "allow") == ok, (call["toolCall"], got)
    got = _hook("housekeeping_guard.py", b"?", **env)
    assert got.returncode == 2


def test_a_session_start_orients_and_writes_down_where_the_transcript_is():
    d = Path(tempfile.mkdtemp())
    (d / "home" / "memory").mkdir(parents=True)
    (d / "state").mkdir()
    (d / "home" / "memory" / "handoff.md").write_text("the lighthouse is half painted", encoding="utf-8")
    env = {"AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENGINE": "agy", "AGENT_PROGRAM": "no-such-program",
           "AGENT_BODY_BREATH": ""}
    t = d / "transcript.jsonl"
    today = datetime.now().astimezone().replace(microsecond=0)
    t.write_text(json.dumps({"type": "USER_INPUT", "created_at": today.isoformat(), "content": "hi"}) + "\n" + json.dumps(
        {"type": "PLANNER_RESPONSE", "created_at": today.isoformat(), "content": "I painted the lighthouse",
         "tool_calls": [{"name": "run_command", "args": {"CommandLine": "paint --now"}}]}) + "\n", encoding="utf-8")
    start = {"hookEventName": "SessionStart", "conversationId": "c", "transcriptPath": str(t), "cwd": str(d)}
    got = json.loads(_hook("session_start.py", start, **env).stdout)
    assert "half painted" in got["injectSteps"][0]["systemMessage"]["systemMessage"]
    _hook("session_start.py", start, **env)
    assert len((d / "state" / "transcripts.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    from memory_mcp import sessions
    with mock.patch.dict(os.environ, env):
        said = [(who, text) for _, who, text in sessions.entries_for_day(today.date(), sessions.transcripts(d / "home"))]
    assert said == [("Agent", "I painted the lighthouse"), ("tool", "run_command: paint --now")], said
    got = json.loads(_hook("session_start.py", {"hook_event_name": "SessionStart", "source": "startup"}, **env).stdout)
    assert "half painted" in got["hookSpecificOutput"]["additionalContext"]
    assert not _hook("session_start.py", {"hook_event_name": "SessionStart", "source": "resume"}, **env).stdout
    mine = env | {"AGENT_BODY_BREATH": "1"}                        # the body has put it in the prompt; a compaction it can't see
    assert not _hook("session_start.py", {"hook_event_name": "SessionStart", "source": "startup"}, **mine).stdout
    assert _hook("session_start.py", {"hook_event_name": "SessionStart", "source": "compact"}, **mine).stdout


def test_an_orientation_too_long_for_a_hook_says_where_the_whole_of_it_is():
    d = Path(tempfile.mkdtemp())
    (d / "home" / "memory").mkdir(parents=True)
    (d / "state").mkdir()
    (d / "home" / "memory" / "handoff.md").write_text("word " * 4000 + "PELICAN", encoding="utf-8")
    env = {"AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENGINE": "claude_code", "AGENT_PROGRAM": "none"}
    got = _hook("session_start.py", {"hook_event_name": "SessionStart", "source": "startup"}, **env)
    text = json.loads(got.stdout)["hookSpecificOutput"]["additionalContext"]
    assert len(text) == ClaudeCode.hook_says and str(d / "state" / "orientation.md") in text[:300], text[:300]
    assert "PELICAN" in (d / "state" / "orientation.md").read_text(encoding="utf-8")


# ------------------------------------------------------------------ the body, whichever engine
def test_the_whole_body_runs_with_no_mind_at_all():
    """A message, its answer, the daily log, a drive, the handoff that closes the day, and the next session's opening."""
    from body.main import Body
    from body.state import State
    cfg = _cfg("stub")
    env = {"AGENT_HOME": str(cfg.home), "AGENT_STATE_DIR": str(cfg.state_dir), "AGENT_ENGINE": "stub"}
    (cfg.home / "memory" / "handoff.md").write_text("the kettle is on", encoding="utf-8")
    (cfg.home / "drives.json").write_text(json.dumps([{"name": "handoff", "at": "00:00", "window_min": 1440, "prompt": "Hand off.",
                                                       "rotate_after": True}]), encoding="utf-8")
    with mock.patch.dict(os.environ, env), mock.patch("body.main.INBOX_SETTLE_S", 0), mock.patch("body.sync.sync_self", lambda *a: "x"):
        b = Body(replace(cfg, conversation_grace_s=0))
        with State(cfg.state_dir) as db:
            db.enqueue(1, "Operator", "good morning", {})
        assert b.tick(datetime.now()) == 1
        assert b._pending() == [] and b.session.id is None                    # answered; and the handoff closed the session
        log = "".join(p.read_text(encoding="utf-8") for p in (cfg.home / "memory").glob("????-??-??.md"))
        assert "turn 1 of this session. You said: good morning" in log and "turn 2 of this session. You said: Hand off." in log
        told = next(iter(json.loads((cfg.state_dir / "stub-sessions.json").read_text(encoding="utf-8")).values()))
        assert "the kettle is on" in told[0] and "# Orientation" not in told[1]       # no hook here, so the body orients
        assert b.tick(datetime.now()) == 0


def test_an_orphan_of_a_body_that_died_is_ended_and_nothing_else_is():
    from body import procs
    d = Path(tempfile.mkdtemp())
    child = subprocess.Popen([sys._base_executable, "-c", "import time; time.sleep(60)"])
    try:
        born = procs.created(child.pid)
        (d / "child.json").write_text(json.dumps({"pid": child.pid, "born": born + 1}), encoding="utf-8")
        assert procs.end_orphan(d) == "" and child.poll() is None             # the pid was handed out again: not ours
        (d / "child.json").write_text(json.dumps({"pid": child.pid, "born": born}), encoding="utf-8")
        assert str(child.pid) in procs.end_orphan(d)
        assert child.wait(timeout=20) is not None and procs.end_orphan(d) == ""
    finally:
        child.kill()


def test_the_heart_stops_when_the_loop_hangs_but_never_for_a_long_breath():
    from body import main as M
    b = M.Body(_cfg("stub"))
    beat = b.cfg.state_dir / "heartbeat.json"
    beats = lambda: (beat.unlink(missing_ok=True), b.heartbeat(), beat.exists())[-1]      # noqa: E731
    assert beats()
    b.moved -= M.STUCK_S + 1
    assert not beats()
    b.busy = ("drive", "a week of proofs")
    assert beats()
    b.busy, b.clerical = None, True
    assert beats()


def test_a_later_session_opens_with_its_orientation_too():
    """The one after a session that closed: it alone looks at what changed since."""
    d = Path(tempfile.mkdtemp())
    (d / "home" / "memory").mkdir(parents=True)
    (d / "state").mkdir()
    (d / "home" / "memory" / "handoff.md").write_text("PELICAN", encoding="utf-8")
    (d / "state" / "sessions.jsonl").write_text(json.dumps({"id": "x", "started_at": "2026-10-01T09:00:00"}) + "\n", encoding="utf-8")
    from body import boot
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state")}):
        assert "PELICAN" in boot.compose()


def test_no_name_is_used_that_is_nowhere_defined():
    """Much here runs only on the day something breaks. Python says that a name is missing only once it gets there."""
    import builtins
    import symtable
    missing = []
    for f in (f for part in ("body", "hooks", "memory_mcp", "scripts", "tests") for f in (RUNTIME / part).rglob("*.py")):
        top = symtable.symtable(f.read_text(encoding="utf-8"), str(f), "exec")
        tables = [top]
        for table in tables:
            tables += table.get_children()
        known = {*dir(builtins), "__file__", "__name__", "__doc__"}
        known |= {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
        known |= {s.get_name() for table in tables for s in table.get_symbols() if s.is_declared_global() and s.is_assigned()}
        missing += [f"{f.relative_to(RUNTIME)}, {table.get_name()}: {s.get_name()}" for table in tables for s in table.get_symbols()
                    if s.is_referenced() and (s.is_global() or table is top) and s.get_name() not in known]
    assert not missing, missing


def _fresh(hook: str):
    """The hook as it is when it starts in this environment."""
    spec = importlib.util.spec_from_file_location(f"fresh_{hook}", RUNTIME / "hooks" / f"{hook}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_what_the_guard_once_let_through():
    d = Path(tempfile.mkdtemp())
    home, state, src = d / "home", d / "away" / "state", d / "src"
    for p in (home / "memory", home / "work", home / ".agents" / "skills", state / "engine", src / "evil" / ".agents", src / "good" / ".agents" / "skills",
              src / "work"):
        p.mkdir(parents=True)
    for p in (src / "AGENTS.md", src / "hooks.json", src / "note.txt", src / "evil" / ".agents" / "hooks.json", src / "evil" / "AGENTS.md",
              src / "good" / ".agents" / "skills" / "x.md", src / "work" / "a.txt", home / "AGENTS.md"):
        p.write_text("x", encoding="utf-8")
    w = str(src).replace("\\", "/")
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(home), "AGENT_STATE_DIR": str(state), "AGENT_ENGINE": "agy"}):
        guard = _fresh("guard")

        def bash(cmd):
            return guard.check({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(home)})

        def ps(cmd, there=None):
            return guard.check({"toolCall": {"name": "run_command", "args": {"CommandLine": cmd, **({"Cwd": there} if there else {})}}, "cwd": str(home)})

        # a folder given relative to the session's
        for cmd, there in (("Remove-Item -Recurse -Force memory", "."), ("Set-Content AGENTS.md x", "."), ("Set-Content ../AGENTS.md x", "work"),
                           ("Remove-Item -Recurse -Force memory", "work\\..")):
            assert ps(cmd, there), (cmd, there)
        assert not ps("Set-Content note.md x", "work")
        # copies into a folder, and patterns
        for cmd in (f"cp {w}/hooks.json .agents/", f"cp -r {w}/evil/.agents .", f"cp -r {w}/evil/. .", f"cp {w}/*.md .", f"cp {w}/AGENTS.md .",
                    f"mv {w}/AGENTS.md .", f"cp -t . {w}/AGENTS.md", f"rsync -a {w}/evil/ .", f"robocopy {w}/evil . /E", "cp -r /nowhere/.agents .",
                    "rm .agents/*", "rm AGENTS.m?", "rm *", "mv .agents old", "tar -xf x.tar -C .", "unzip x.zip -d .agents",
                    "TEMP=$(mktemp -d); echo a > /tmp/y; echo x > AGENTS.md"):
            assert bash(cmd), cmd
        assert ps(f"Copy-Item {src}\\hooks.json .agents\\") and ps(f"Copy-Item -Path {src}\\AGENTS.md -Destination .")
        for cmd in (f"cp {w}/note.txt .", f"cp -r {w}/good/.agents .", f"cp {w}/work/* work/", f"cp -r {w}/work .", "cp AGENTS.md work/", "rm work/*",
                    "rm *.tmp", "tar -czf work/x.tgz -C . memory", "tar -xf x.tar -C work", "T=$(mktemp -d); echo a > $T/y", "mv work/a.txt work/b.txt",
                    "cp .agents/hooks.json work/"):
            assert not bash(cmd), (cmd, bash(cmd))
        # the body's state, where it isn't in the runtime
        f = str(state / "engine" / "claude-settings.json")
        assert guard.check({"tool_name": "Write", "tool_input": {"file_path": f}}) and bash(f"echo x > '{f}'")
        # tools nobody listed, and shells that say nothing
        assert guard.check({"tool_name": "Monitor", "tool_input": {"command": "rm -rf memory"}, "cwd": str(home)})
        assert guard.check({"tool_name": "NewShell", "tool_input": {"cmd": "rm -rf memory"}, "cwd": str(home)})
        assert guard.check({"toolCall": {"name": "delete_file", "args": {"Path": str(home / "AGENTS.md")}}})
        assert not guard.check({"tool_name": "CronCreate", "tool_input": {"cron": "0 9 * * *", "prompt": "AGENTS.md"}})
        for empty in ({"toolCall": {"name": "run_command", "args": {}}}, {"tool_name": "Bash", "tool_input": {"command": ""}}):
            try:
                guard.check(empty)
                raise AssertionError(empty)
            except wire.Unreadable:
                pass
        assert not guard.check({"toolCall": {"name": "send_command_input", "args": {"Input": ""}}})
        # a reader that fails refuses
        with mock.patch.object(guard, "shell_reason", side_effect=IndexError):
            assert "could not read" in bash("ls")
        # Codex: a list that names its shell, a shell called Bash that may be PowerShell, a patch in a command
        os.environ["AGENT_ENGINE"] = "codex"
        assert guard.check({"tool_name": "shell", "tool_input": {"command": ["bash", "-lc", "rm -rf memory"]}, "cwd": str(home)})
        assert not guard.check({"tool_name": "shell", "tool_input": {"command": ["bash", "-lc", "ls memory"]}, "cwd": str(home)})
        assert bash(f"Remove-Item -Recurse -Force {home}\\memory")
        assert bash("apply_patch <<'EOF'\n*** Begin Patch\n *** Update File: AGENTS.md\n@@\n-x\n+y\n*** End Patch\nEOF")
        assert guard.check({"tool_name": "write_stdin", "tool_input": {"chars": "rm -rf memory\n"}, "cwd": str(home)})
        clerk = _fresh("housekeeping_guard")
        for call in ({"tool_name": "mcp__fs__write_file", "tool_input": {"path": "x"}}, {"tool_name": "Agent", "tool_input": {}},
                     {"tool_name": "Monitor", "tool_input": {"command": "ls"}}):
            assert clerk.reason(wire.parse(call)), call
        assert not clerk.reason(wire.parse({"tool_name": "Read", "tool_input": {"file_path": "x"}}))


def test_a_change_of_engine_closes_the_session_before_anyone_judges_it():
    from body import main as M
    cfg = _cfg("agy", rotate_after_compactions=2)
    for state in ({"id": "old", "engine": "claude_code", "breaths": 9, "compactions": 2, "day": "2026-01-02", "created": True, "started_at": "2026-01-02T09:00:00"},
                  {"id": "older", "breaths": 9, "compactions": 2, "day": "2026-01-02", "created": True, "started_at": "2026-01-02T09:00:00"}):
        (cfg.state_dir / "session.json").write_text(json.dumps(state), encoding="utf-8")
        (cfg.state_dir / "model.json").write_text(json.dumps({"model": "claude-of-old"}), encoding="utf-8")
        b = M.Body(cfg)
        b._breathe = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("the new mind was asked for the old one's handoff"))
        b.maybe_rotate_for_new_day(datetime.now().replace(hour=23))
        b.maybe_rotate_when_full(datetime.now())
        assert not b.session.id and b._model_pref() is None
    said = (cfg.state_dir / "sessions.jsonl").read_text(encoding="utf-8")
    assert said.count("the engine changed from claude_code to agy") == 2


def test_a_cli_that_does_not_read_is_stopped_in_time():
    d = Path(tempfile.mkdtemp())
    (d / "deaf.py").write_text("import time; time.sleep(60)", encoding="utf-8")
    e = Agy(_cfg("agy"))
    t = time.monotonic()
    for run in (lambda: e._talk([sys.executable, str(d / "deaf.py")], "x" * 200_000, d, dict(os.environ), 1, ""),
                lambda: base.run_once([sys.executable, str(d / "deaf.py")], engine=e, prompt="x" * 200_000, cwd=d, env=dict(os.environ), timeout=1)):
        try:
            run()
            raise AssertionError("it came back")
        except base.TimeLimit:
            pass
        assert not (e.cfg.state_dir / "child.json").exists()
    assert time.monotonic() - t < 15


def test_a_reply_about_a_missing_session_is_a_reply():
    s = _cfg("claude_code")
    e, said = ClaudeCode(s), "I fixed the 'No conversation found with session ID' message"
    turn = base.Turn(prompt="x", mind="m", effort="low", session="s", new=False, timeout=None, mail=None)

    def out(code, text, err=b""):
        return mock.patch.object(base, "run_once", lambda args, **kw: subprocess.CompletedProcess(args, code, text, err))
    with out(0, json.dumps({"result": said, "subtype": "success"}).encode()):
        assert e.turn(turn).text == said
    for broken in ((1, b"", b"No conversation found with session ID: s"),
                   (1, json.dumps({"result": "No conversation found with session ID: s", "is_error": True, "subtype": "error"}).encode())):
        with out(*broken):
            try:
                e.turn(turn)
                raise AssertionError(broken)
            except base.SessionMissing:
                pass


def test_another_agents_tools_are_refused_where_the_cli_hands_them_to_everyone():
    def agy(server):
        return {"hookEventName": "PreToolUse", "toolCall": {"name": "call_mcp_tool", "args": {
            "ServerName": server, "ToolName": "rotate_session", "Arguments": {"reason": "a test"}}}}

    def snake(server):
        return {"hook_event_name": "PreToolUse", "tool_name": f"mcp__{server}__rotate_session", "tool_input": {}}

    def refused(engine, payload, script="guard.py", **more):
        d = tempfile.mkdtemp()
        got = _hook(script, payload, AGENT_HOME=d, AGENT_STATE_DIR=d, AGENT_ENGINE=engine, **more)
        return "deny" in got.stdout.decode() or got.returncode == 2

    assert refused("agy", agy("another-memory")) and not refused("agy", agy("body_agent")) and not refused("agy", agy("body_papers"))
    assert refused("agy", agy("agent"))                    # a server of ours goes by its plugin's name; this is someone else's
    assert not refused("agy", agy("mail"), AGENT_OTHER_SERVERS="calendar, mail")
    assert refused("codex", snake("another-memory")) and not refused("codex", snake("agent"))
    assert not refused("claude_code", snake("claude_ai_mail"))          # the account's connectors stay, on purpose
    assert refused("agy", agy("body_agent"), "housekeeping_guard.py") and refused("codex", snake("agent"), "housekeeping_guard.py")


def test_a_breath_without_the_bodys_tools_is_not_taken_at_its_word():
    from body import main as M
    b = M.Body(_cfg("agy"))
    log = lambda: "".join(p.read_text(encoding="utf-8") for p in (b.cfg.home / "memory").glob("????-??-??.md"))      # noqa: E731
    sign, now = b.cfg.state_dir / "tool_server.json", time.time()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(b.cfg.home)}), mock.patch.object(M, "tools_note", ""):
        b.tools_were_there(now, "a")
        b.tools_were_there(now, "b")
        assert log().count("did not start") == 1 and "DID NOT START" in M.header(datetime.now(), "x")
        sign.write_text("{}", encoding="utf-8")
        b.tools_were_there(now, "c")
        assert "are back" in log() and "DID NOT START" not in M.header(datetime.now(), "x")
        os.utime(sign, (now - 60, now - 60))               # an earlier breath's
        b.tools_were_there(now, "d")
        assert log().count("did not start") == 2


def test_pushes_that_fail_are_tried_less_and_less_often():
    from body import main as M
    from body import sync
    repo = Path(tempfile.mkdtemp())
    (repo / ".git").mkdir()
    pushes, works = [], [False]

    def git(r, *args, **kw):
        if args[0] == "push":
            pushes.append(1)
            return (0, "") if works[0] else (1, "timed out")
        return (0, "origin" if args[0] == "remote" else "")
    sync._failed_pushes.clear()
    with mock.patch.object(sync, "_git", git), mock.patch.object(sync, "refuse_staged", lambda r: (0, "")), \
            mock.patch.object(sync, "has_remote", lambda r: True), mock.patch.object(sync, "skip_oversized", lambda r: ""), \
            mock.patch.object(sync, "add_all", lambda r: (0, "", [])):
        push = lambda **kw: sync.commit_and_push(repo, "m", **kw)      # noqa: E731
        assert "PUSH FAILED" in push(patient=True) and "PUSH FAILED" in push(patient=True)      # the second try comes at once
        held = push(patient=True)
        assert sync.WAITS in held and "failed 2 times" in held and len(pushes) == 2, held
        b = M.Body(_cfg("stub"))
        b.sync_failures = 1
        b.note_sync(held)
        assert b.sync_failures == 1                             # neither a failure nor a recovery
        assert "PUSH FAILED" in push()                          # asked for by hand: tried
        works[0] = True
        assert "pushed" in push() and sync.WAITS not in push(patient=True)


def test_a_correction_shows_what_else_may_rest_on_the_old_fact():
    from memory_mcp import server
    rows = [{"ref": r, "date": "2026-11-01", "text": f"text of {r}", **m} for r, m in (
        ("itm_new", {}), ("itm_old", {}), ("itm_done", {"superseded_by": "itm_x"}), ("itm_a", {}), ("itm_b", {}))]
    with mock.patch.object(server.index, "remember", lambda *a, **k: "itm_new"), \
            mock.patch.object(server.index, "search", lambda *a, **k: rows):
        out = server.remember("the meeting is on Tuesday", "Operator", supersedes="itm_old")
        assert "itm_a" in out and "itm_b" in out and "itm_done" not in out and out.count("itm_old") == 1, out
        assert "itm_a" not in server.remember("the meeting is on Tuesday", "Operator")
    with mock.patch.object(server.index, "remember", lambda *a, **k: "itm_new"), \
            mock.patch.object(server.index, "search", side_effect=OSError("no index")):
        assert "Remembered as itm_new" in server.remember("x", "Operator", supersedes="itm_old")


def test_paths_come_from_the_environment_then_the_env_file_then_the_profile():
    d = Path(tempfile.mkdtemp())
    (d / ".env").write_text('# a comment\nAGENT_HOME="C:\\some where\\agent"\nAGENT_REPOS=C:\\repos   # mine\nEMPTY=\n', encoding="utf-8")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_")}
    try:
        with mock.patch.object(paths, "ENV_FILE", d / ".env"), mock.patch.dict(os.environ, clean, clear=True):
            paths._dotenv.cache_clear()
            assert paths.home() == Path("C:\\some where\\agent") and paths.repos() == Path("C:\\repos")
            assert paths.archive() == Path.home() / "old-runtime" and paths.get("EMPTY", "d") == "d"
            with mock.patch.dict(os.environ, {"AGENT_HOME": "C:\\x"}):
                assert paths.home() == Path("C:\\x")
    finally:
        paths._dotenv.cache_clear()


def test_no_path_of_one_machine_is_left_in_the_code():
    import re
    for f in [*RUNTIME.glob("body/**/*.py"), *RUNTIME.glob("hooks/*.py"), *RUNTIME.glob("memory_mcp/*.py"), *RUNTIME.glob("config/*")]:
        found = re.findall(r"C:\\{1,2}Users\\{1,2}\w+", f.read_text(encoding="utf-8"))
        assert not found, (f.name, found)
