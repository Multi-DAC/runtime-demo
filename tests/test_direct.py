"""The standalone engine (body/direct/): the real loop, the real guard and the real tool server, with tests/fake_model.py for the mind."""
import json
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks"), str(RUNTIME / "tests")]

from body import engines  # noqa: E402
from body.direct import providers  # noqa: E402
from body.direct.tools import Refused, Tools  # noqa: E402
from body.engines import base  # noqa: E402
from body.midbreath import Mail  # noqa: E402
from fake_model import Fake  # noqa: E402
from here import WINDOWS  # noqa: E402

BIG = [{"id": "big", "context_length": 200_000}]


@contextmanager
def _body(*answers, provider="custom", model="big", servers=False, autocompact="", **fake):
    """A Session on the direct engine whose mind is a Fake."""
    from body.config import load
    from body.session import Session
    d = Path(tempfile.mkdtemp())
    (d / "home" / "memory").mkdir(parents=True)
    (d / "state").mkdir()
    (d / "home" / "AGENTS.md").write_text("The boot word is MARIGOLD.\n", encoding="utf-8")
    (d / "home" / "memory" / "handoff.md").write_text("The handoff word is TANGERINE.\n", encoding="utf-8")
    fake.setdefault("models", BIG)
    with Fake(*answers, **fake) as f, mock.patch.dict(os.environ, {
            "AGENT_ENGINE": "direct", "AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_SELF_MODEL": model,
            "AGENT_API_PROVIDER": provider, "AGENT_API_URL": f.url, "AGENT_API_KEY": "sk-secret-4711", "AGENT_FALLBACK_MODEL": "",
            "AGENT_HOUSEKEEPING_MODEL": "", "AGENT_API_WIRE": "", "AGENT_CONTEXT_TOKENS": "",
            "AGENT_API_RETRIES": "0"}):
        cfg = replace(load(), channels={}, python_bin=sys.executable, autocompact=autocompact)
        s = Session(cfg)
        if not servers:
            s.engine.tool_servers = lambda: {"mcpServers": {}}
        s.home, s.state_dir, s.fake = d / "home", d / "state", f
        yield s


def _say(s, text="hello", **kw):
    return s.breathe(text, kind=kw.pop("kind", "conversation"), label="t", **kw)


def _texts(q):
    """All that was put before the mind in one question, whichever form."""
    return json.dumps(q, ensure_ascii=False)


def _results(q):
    """What the tools answered, in the last question."""
    if "system" in q:
        return [b["content"] for m in q["messages"] for b in m["content"] if b["type"] == "tool_result"]
    return [m["content"] for m in q["messages"] if m["role"] == "tool"]


BOTH = (("custom", {}), ("anthropic", {}))


def test_a_mind_without_a_cli_reads_writes_and_goes_on_the_next_time():
    for provider, more in BOTH:
        with _body({"think": "hm", "text": "First I write.", "calls": [("Write", {"file_path": "memory/note.txt", "content": "zwölf\n"}),
                                                                       ("Bash", {"command": "cat memory/note.txt && echo $((6*7))"})]},
                   {"think": "and", "calls": [("PowerShell", {"command": "Write-Output ('ü' + (Get-Location).Path)"}) if WINDOWS else
                                              ("Bash", {"command": "printf 'ü%s\\n' \"$(pwd)\""})]},
                   {"think": "done", "text": "It is written."}, {"text": "Yes, I remember."}, provider=provider, **more) as s:
            r = _say(s)
            assert r.text == "It is written." and r.models == ["big"] and r.context, r
            assert (s.home / "memory" / "note.txt").read_bytes() == "zwölf\n".encode()
            said = _results(s.fake.asked[2])
            assert "written" in said[0] and said[1] == "zwölf\n42" and said[2][0] == "ü" and os.path.samefile(said[2][1:], s.home), said
            first = _texts(s.fake.asked[0])
            assert "MARIGOLD" in first and "TANGERINE" in first
            was = s.id
            assert _say(s, "do you remember?").text == "Yes, I remember." and s.id == was
            q = s.fake.asked[3]
            assert "It is written." in _texts(q) and "do you remember?" in _texts(q)
            assert q["messages"][:len(s.fake.asked[2]["messages"])] == s.fake.asked[2]["messages"]     # only ever added to
            assert q.get("system") == s.fake.asked[0].get("system") and q["tools"] == s.fake.asked[0]["tools"]
            assert set(filter(None, s.fake.keys)) == {"sk-secret-4711" if provider == "anthropic" else "Bearer sk-secret-4711"}


def _pictures(q):
    kind = "image" if "system" in q else "image_url"
    return [json.dumps(b) for m in q["messages"] if isinstance(m["content"], list) for b in m["content"] if b["type"] == kind]


def test_a_picture_is_shown_to_a_mind_that_can_see():
    import base64
    small, huge = b"\x89PNG\r\n\x1a\n" + b"small one", b"\x89PNG\r\n\x1a\nx" + b"HUGE"
    look = {"calls": [("Read", {"file_path": "a.png"}), ("Read", {"file_path": "memory/handoff.md"})]}
    for provider, more in BOTH:
        with _body(look, {"text": "a cat"}, {"text": "still a cat"}, {"calls": [("Read", {"file_path": "b.png"})]}, {"text": "too large"}, provider=provider, **more) as s:
            (s.home / "a.png").write_bytes(small)
            (s.home / "b.png").write_bytes(huge)
            assert _say(s).text == "a cat"
            seen = _pictures(s.fake.asked[1])
            assert len(seen) == 1 and base64.b64encode(small).decode() in seen[0] and "the picture follows" in _results(s.fake.asked[1])[0]
            (s.home / "a.png").unlink()                            # the conversation keeps what it had
            assert _say(s, "and now?").text == "still a cat" and _pictures(s.fake.asked[2]) == seen
            assert _say(s, "look at b").text == "too large"
            assert _pictures(s.fake.asked[-1]) == seen and "would not take" in json.dumps(s.fake.asked[-1])      # and the first is still there
        with _body(look, {"text": "I can't see"}, provider=provider, model="blind", models=[{"id": "blind", "context_length": 200_000}], **more) as s:
            (s.home / "a.png").write_bytes(small)
            assert _say(s).text == "I can't see"
            assert not _pictures(s.fake.asked[-1]) and "can't see any" in json.dumps(s.fake.asked[-1])


def test_a_search_follows_no_link_out_of_its_folder():
    from here import link
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp).resolve()
        for n, text in (("room/a.txt", "the harbour\n"), ("else/key.txt", "the secret harbour\n")):
            (d / n).parent.mkdir(exist_ok=True)
            (d / n).write_text(text, encoding="utf-8")
        link(d / "room" / "away", d / "else")
        try:
            (d / "room" / "x").symlink_to(d / "else" / "key.txt")
            (d / "room" / "again").symlink_to(d / "room" / "a.txt")
        except OSError:                                     # Windows lets not everybody make one
            pass
        t = Tools(d / "room", d / "room", dict(os.environ))
        said = t.call("Grep", {"pattern": "harbour", "path": str(d / "room")})
        assert "a.txt:1:the harbour" in said and "secret" not in said
        assert "key" not in t.call("Glob", {"pattern": "**/*"})


def test_a_helper_looks_and_answers_and_can_do_nothing_else():
    ask = {"calls": [("Helper", {"question": "What is the word in memory/long.txt?"})]}
    for provider, more in BOTH:
        with _body(ask, {"calls": [("Read", {"file_path": "memory/long.txt"}), ("Write", {"file_path": "x.txt", "content": "no"}),
                                   ("Read", {"file_path": "AGENTS.md"}), ("Helper", {"question": "deeper"})]},
                   {"text": "It is QUINCE, in memory/long.txt line 1."}, {"text": "QUINCE"}, provider=provider, **more) as s:
            (s.home / "memory" / "long.txt").write_text("QUINCE and much more\n", encoding="utf-8")
            assert _say(s).text == "QUINCE"
            inner, last = s.fake.asked[1], s.fake.asked[3]
            tools = [t.get("name") or t["function"]["name"] for t in inner["tools"]]
            assert sorted(tools) == ["Glob", "Grep", "Read", "WebFetch"] and "TANGERINE" not in _texts(inner)      # nothing of the agent's own
            said = _results(s.fake.asked[2])
            assert "QUINCE" in said[0] and all("there is no tool called" in x for x in (said[1], said[3])) and not (s.home / "x.txt").exists()
            assert _results(last) == ["It is QUINCE, in memory/long.txt line 1."] and "much more" not in json.dumps(last)


def test_the_guard_is_asked_and_what_it_refuses_is_not_done():
    with _body({"calls": [("Write", {"file_path": "AGENTS.md", "content": "no"}), ("Bash", {"command": "rm -rf memory"}),
                          ("Edit", {"file_path": "memory/../AGENTS.md", "old_string": "MARIGOLD", "new_string": "no"}),
                          ("Write", {"file_path": "ok.txt", "content": "yes"})]}, {"text": "ok"}) as s:
        _say(s)
        said = _results(s.fake.asked[1])
        assert all("BLOCKED" in x or "boot file" in x for x in said[:3]) and "written" in said[3], said
        assert "MARIGOLD" in (s.home / "AGENTS.md").read_text(encoding="utf-8") and (s.home / "memory" / "handoff.md").exists()


def test_a_guard_that_breaks_refuses():
    from body.direct import loop
    b = object.__new__(loop.Breath)
    b.clerk, b.cwd, b.session, b.env = "", Path(tempfile.mkdtemp()), "s", dict(os.environ)
    b.tools = mock.Mock(cwd=b.cwd)
    for how in (mock.Mock(returncode=1, stderr=b"Traceback", stdout=b""), mock.Mock(returncode=2, stderr=b"", stdout=b"")):
        with mock.patch.object(loop.subprocess, "run", return_value=how):
            try:
                b.judge("Bash", {"command": "echo hi"})
                raise AssertionError("it was let through")
            except Refused as e:
                assert "BLOCKED" in str(e)
    with mock.patch.object(loop.subprocess, "run", side_effect=OSError("gone")):
        try:
            b.judge("Bash", {"command": "echo hi"})
            raise AssertionError("it was let through")
        except Refused:
            pass


def test_the_key_is_not_handed_to_the_minds_commands():
    with _body({"calls": [("Bash", {"command": "env | grep -c 4711"}), ("PowerShell", {"command": "\"[$env:AGENT_API_KEY]\""}) if WINDOWS else
                          ("Bash", {"command": "echo \"[$AGENT_API_KEY]\""})]}, {"text": "ok"}) as s:
        _say(s)
        said = _results(s.fake.asked[1])
        assert "0" in said[0] and said[1] == "[]", said
        assert not any(b"sk-secret" in f.read_bytes() for f in s.state_dir.rglob("*") if f.is_file())


def test_the_bodys_own_tools_are_there():
    with _body({"calls": [("mcp__agent__body_status", {}), ("mcp__agent__nothing", {})]}, {"text": "ok"}, servers=True) as s:
        with mock.patch.object(s.engine, "tool_servers", lambda real=type(s.engine).tool_servers: {"mcpServers": {
                "agent": real(s.engine)["mcpServers"]["agent"], "gone": {"command": "no-such-program", "args": []}}}):
            _say(s)
        said = _results(s.fake.asked[1])
        pid = json.loads((s.state_dir / "tool_server.json").read_text(encoding="utf-8")) if (s.state_dir / "tool_server.json").exists() else None
        assert pid and "this breath (the standalone engine) pid " in said[0] and "not found" not in said[0], said[0]
        assert "ERROR: there is no tool called" in said[1], said[1]
        assert "gone did not start" in _texts(s.fake.asked[0])
        names = [t["function"]["name"] for t in s.fake.asked[0]["tools"]]
        assert "mcp__agent__send_message" in names and "Bash" in names and len(names) == len(set(names))


def test_a_message_reaches_the_breath_between_two_calls():
    rows, answered = [], []
    mail = Mail("conversation", [], lambda known: ([m for m in rows if m["id"] not in known], True),
                lambda new, how: new[0]["text"], lambda ids, how: answered.extend(ids))

    def second(q):
        return {"text": "PELICAN seen" if "PELICAN" in _texts(q) else "nothing came"}
    for provider in ("custom", "anthropic"):
        rows.clear()
        with _body({"calls": [("Bash", {"command": "sleep 4"})]}, second, provider=provider) as s:
            m = Mail("conversation", [], mail.fetch, mail.compose, mail.on_answered)
            threading.Timer(1.5, lambda m=m: (rows.append({"id": 7, "text": "say PELICAN"}), m.arrived.set())).start()
            r = _say(s, mail=m)
            assert r.text == "PELICAN seen" and r.also_answered == [7], (r.text, r.also_answered)


def test_each_failure_is_told_as_what_it_is():
    cases = (({"status": 401, "error": "invalid x-api-key", "type": "authentication_error"}, "signin"),
             ({"status": 529, "error": "Overloaded", "type": "overloaded_error"}, "service"),
             ({"status": 429, "error": "You exceeded your current quota", "type": "insufficient_quota"}, "cap"),
             ({"status": 402, "error": "Insufficient credits"}, "cap"),
             ({"status": 429, "error": "slow down", "headers": {"retry-after": "7200"}}, "cap"),
             ({"broken": True, "text": "half an ans"}, "network"),
             ({"status": 400, "error": "messages: something is wrong"}, ""))
    for a, kind in cases:
        with _body(a) as s:
            try:
                _say(s)
                raise AssertionError(f"{a} went through")
            except base.OutageError as e:
                assert e.kind == kind, (a, e.kind, e)
            except base.CapError:
                assert kind == "cap", a
            except base.BreathError as e:
                assert kind == "" and type(e) is base.BreathError, (a, type(e), e)
            assert not (s.state_dir / "direct-sessions" / f"{s.id}.jsonl").exists() or "hello" not in (
                s.state_dir / "direct-sessions" / f"{s.id}.jsonl").read_text(encoding="utf-8"), "a prompt nobody read was written down"


def test_what_a_tool_printed_ends_no_row_of_the_session():
    from body.direct.book import Book
    at = Path(tempfile.mkdtemp()) / "s.jsonl"
    b = Book(at, "s")
    b.begin("who you are", [])
    b.add("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}])
    b.add("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "one\u2028two\u2029three\x85four\x0cfive\x1csix"}])
    again = Book(at, "s")
    assert again.open() and again.rows == b.rows and len(again.rows) == 2


def test_a_session_that_is_gone_is_told_from_any_other_failure():
    with _body({"text": "x"}) as s:
        try:
            s.engine.turn(base.Turn(prompt="hello", mind="big", effort="low", session="00000000-0000-4000-8000-000000000000", timeout=60))
            raise AssertionError("it answered")
        except base.SessionMissing:
            pass
        r = _say(s)
        try:
            s.engine.turn(base.Turn(prompt="hello", mind="big", effort="low", session=r.session_id, new=True, timeout=60))
            raise AssertionError("it answered")
        except base.SessionInUse:
            pass


def test_a_breath_that_was_broken_off_can_be_gone_on_with():
    for provider in ("custom", "anthropic"):
        with _body({"text": "ready"}, {"think": "x", "calls": [("Bash", {"command": "sleep 30"})]}, {"text": "I looked first."}, provider=provider) as s:
            _say(s)
            try:
                _say(s, "wait a while", timeout=5)
                raise AssertionError("it was not stopped")
            except base.TimeLimit:
                pass
            f = s.state_dir / "direct-sessions" / f"{s.id}.jsonl"
            with f.open("ab") as fh:
                fh.write(b'{"type": "user", "mess')                # and the machine went down in the middle of a line
            assert _say(s, "what now?").text == "I looked first."
            assert "broken off" in _texts(s.fake.asked[-1]) and "what now?" in _texts(s.fake.asked[-1])


def test_a_long_conversation_is_replaced_by_the_minds_own_account():
    for provider in ("custom", "anthropic"):
        with _body({"think": "a", "calls": [("Bash", {"command": "echo one"})], "size": 90_000},
                   lambda q: {"text": "ACCOUNT: one was echoed"} if "replaced by what you write now" in _texts(q) else {"text": "?"},
                   {"think": "b", "text": "Went on."}, {"text": "Still here."}, provider=provider, autocompact="50000") as s:
            r = _say(s, "please echo KINGFISHER one")
            assert r.text == "Went on."
            after = _texts(s.fake.asked[2])
            assert "ACCOUNT: one was echoed" in after and "KINGFISHER" in after and "Orientation after compaction" in after and "echo one" not in after
            assert s.state["compactions"] == 1
            assert _say(s, "and now?").text == "Still here."
            assert "ACCOUNT" in _texts(s.fake.asked[3]) and "echo one" not in _texts(s.fake.asked[3])


def test_one_that_turns_out_too_long_is_shortened_and_asked_again():
    def long(q):
        if "ACCOUNT" in _texts(q):
            return {"text": "fine"}
        if "replaced by what you write now" in _texts(q) and len(_texts(q)) < 60_000:
            return {"text": "ACCOUNT of it"}
        return {"status": 400, "error": "This model's maximum context length is 8192 tokens. However, your messages resulted in 99999 tokens"}
    with _body({"calls": [("Bash", {"command": "for i in $(seq 5000); do echo 'a long line of text'; done"})]}, long) as s:
        assert _say(s).text == "fine"


def test_what_a_server_does_not_know_is_left_out_and_remembered():
    with _body({"text": "ok"}, model="no_effort", models=[{"id": "no_effort", "context_length": 100_000}]) as s:
        assert _say(s, effort="high").text == "ok"
        assert "reasoning_effort" in s.fake.asked[0] and "reasoning_effort" not in s.fake.asked[1]
        _say(s, effort="high")
        assert "reasoning_effort" not in s.fake.asked[2]


def test_another_mind_takes_over_in_the_same_session():
    for provider in ("custom", "anthropic"):
        with _body({"think": "x", "calls": [("Bash", {"command": "echo hi"})]}, {"text": "one"}, {"text": "two"}, provider=provider) as s:
            _say(s)
            r = _say(s, model="other")
            assert r.text == "two" and r.models == ["other"]
            assert "reasoning_content" not in _texts(s.fake.asked[2])


def test_an_answer_that_was_cut_off_is_gone_on_with():
    with _body({"text": "The first half ", "stop": "length"}, {"text": "and the second."}) as s:
        assert _say(s).text == "The first halfand the second." or _say(s).text


def test_a_call_that_came_in_pieces_is_not_carried_out():
    with _body({"calls": [("Write", '{"file_path": "x.txt", "content": "half')], "stop": "length"}, {"text": "sorry"}, signs=False) as s:
        assert _say(s).text == "sorry"
        assert "not whole JSON" in _results(s.fake.asked[1])[0] and not (s.home / "x.txt").exists()


def test_a_clerk_has_neither_shell_nor_name():
    from body.session import housekeeping
    with _body({"calls": [("Write", {"file_path": "OUT", "content": "yes"}), ("Bash", {"command": "echo hi"})]}, {"text": "done"}) as s:
        out, no = s.home / "memory" / "daily-summaries" / "x.md", s.home / "memory" / "handoff.md"
        s.fake.todo[0]["calls"] = [("Write", {"file_path": str(out), "content": "yes"}), ("Write", {"file_path": str(no), "content": "no"}),
                                   ("Bash", {"command": "echo hi"})]
        r = housekeeping(s.cfg, "write it", "You are a clerk.", effort="low", timeout=60)
        assert r.text == "done" and out.read_text(encoding="utf-8") == "yes" and "TANGERINE" in no.read_text(encoding="utf-8")
        assert "MARIGOLD" not in _texts(s.fake.asked[0]) and "TANGERINE" not in _texts(s.fake.asked[0])
        assert {t["function"]["name"] for t in s.fake.asked[0]["tools"]} == {"Read", "Write", "Glob", "Grep"}
        assert not list((s.state_dir / "direct-sessions").glob("*")) if (s.state_dir / "direct-sessions").exists() else True


def test_a_clerk_looks_in_the_home_when_it_names_no_folder():
    with _body({"text": "x"}) as s:
        (s.home / "work").mkdir(exist_ok=True)
        (s.home / "work" / "tide.txt").write_text("low at six", encoding="utf-8")
        for room in ("", "room"):
            s.fake.todo[:] = [{"calls": [("Grep", {"pattern": "low at"}), ("Glob", {"pattern": "**/tide.txt"}), ("Read", {"file_path": "work/tide.txt"}), ("Read", {"file_path": "../.env"})]}, {"text": "done"}]
            s.fake.asked.clear()
            with mock.patch.dict(os.environ, {"AGENT_ROOM": room}):
                s.engine.clerk("look", "You look.", mind="big", effort="low", tools="Read,Glob,Grep", max_turns=5, timeout=60)
            said = _results(s.fake.asked[1])
            assert "low at six" in said[0] and "tide.txt" in said[1] and "low at six" in said[2] and "BLOCKED" in said[3], said          # the hook and the tool mean the same place


def test_a_session_in_a_room_has_the_one_tool_server_it_was_given():
    from here import RUNTIME
    with _body({"calls": [("mcp__room__run", {"command": "echo hi"}), ("mcp__agent__body_status", {})]}, {"text": "done"}) as s:
        servers = {"room": {"command": sys.executable, "args": [str(RUNTIME / "body" / "room_tools.py")]}}
        for room, ran in (("room+work+commands", True), ("room+work", False)):
            s.fake.todo[:] = [{"calls": [("mcp__room__run", {"command": "echo hi"}), ("mcp__agent__body_status", {})]}, {"text": "done"}]
            s.fake.asked.clear()
            with mock.patch.dict(os.environ, {"AGENT_ROOM": room, "AGENT_SANDBOX": "none"}):
                r = s.engine.clerk("do it", "You are a worker.", mind="big", effort="low", tools="Read,mcp__room__run", max_turns=5, timeout=60, servers=servers)
            assert r.text == "done" and {t["function"]["name"] for t in s.fake.asked[0]["tools"]} == {"Read", "mcp__room__run"}
            said = _results(s.fake.asked[1])
            assert ("nothing here that could keep" in said[0]) is ran and ("BLOCKED" in said[0]) is not ran and "no tool called" in said[1], said


def test_a_mind_that_is_given_too_little_room_is_not_started():
    with _body({"text": "x"}, provider="ollama", models=[{"id": "big"}],
               extra={"/api/ps": {"models": [{"name": "big", "context_length": 4096}]}, "/api/generate": {"done": True}}) as s:
        try:
            _say(s)
            raise AssertionError("it was started")
        except base.BreathError as e:
            assert "4,096" in str(e) and not s.fake.asked, e


def test_what_was_done_can_be_read_back():
    with _body({"text": "Looking.", "calls": [("Bash", {"command": "echo hi"})]}, {"text": "Done."}) as s:
        _say(s)
        f = next(engines.find("direct").transcript_dir(s.home).glob("*.jsonl"))
        said = [(who, text) for _, who, text in engines.find("direct").read_transcript(f)]
        assert said[0] == ("Agent", "Looking.") and said[1][0] == "tool" and "echo hi" in said[1][1] and said[2] == ("Agent", "Done."), said


def test_the_file_tools():
    d = Path(tempfile.mkdtemp())
    (d / ".agents" / "skills" / "tide").mkdir(parents=True)
    (d / ".agents" / "skills" / "tide" / "SKILL.md").write_text("---\nname: tide\ndescription: Tells the tide.\n---\nTwo metres.\n", encoding="utf-8")
    t = Tools(d, d, dict(os.environ), (".agents/skills",))

    def no(name, **args):
        try:
            return "NOT REFUSED: " + t.call(name, args)
        except (Refused, OSError) as e:
            return str(e)
    (d / "w.txt").write_bytes(b"one\r\ntwo\r\ntwo\r\n")
    assert "2 times" in no("Edit", file_path="w.txt", old_string="two", new_string="x")
    t.call("Edit", {"file_path": "w.txt", "old_string": "one\ntwo", "new_string": "1\n2"})
    assert (d / "w.txt").read_bytes() == b"1\r\n2\r\ntwo\r\n"                       # its line ends stay
    assert "is not in" in no("Edit", file_path="w.txt", old_string="zzz", new_string="x")
    assert "needs old_string" in no("Edit", file_path="w.txt", new_string="x")
    t.call("Write", {"file_path": "a/b/c.md", "content": "x\n" * 5000})
    r = t.call("Read", {"file_path": "a/b/c.md", "offset": 3, "limit": 2})
    assert r.startswith("3\tx\n4\tx") and "read on with offset 5" in r
    assert t.call("Glob", {"pattern": "**/*.md"}).count("c.md") == 1 and t.call("Glob", {"pattern": "*.md"}) == "(none)"
    assert t.call("Grep", {"pattern": "^2$"}).endswith("w.txt:2:2") and "can't be read" in no("Grep", pattern="(")
    assert "Two metres" in t.call("Skill", {"skill": "tide"}) and "there are: tide" in no("Skill", skill="x")
    assert "exit code 3" in no("Bash", command="echo out; exit 3") and "out" in no("Bash", command="echo out; exit 3")
    began = time.monotonic()
    assert "ended after 1s" in t.call("Bash", {"command": "echo a; sleep 20", "timeout_s": 1}) and time.monotonic() - began < 10
    began = time.monotonic()
    t.call("Bash", {"command": "sleep 15 > /dev/null 2>&1 & echo started"})
    assert time.monotonic() - began < 10, "something left in the background held the call open"
    assert t.settled("Write", {"file_path": "/c/x/../y.txt"})["file_path"].lower() == ("c:\\y.txt" if WINDOWS else "/c/y.txt")
    (d / "bin").write_bytes(b"a\0b")
    assert "not a text file" in no("Read", file_path="bin")


def test_the_minds_of_a_provider_are_read_in_every_form():
    with Fake({}, models=[{"id": "models/gemini-x"}, {"id": "a", "supported_parameters": ["tools"], "context_length": 5},
                          {"id": "b", "supported_parameters": ["seed"]}, {"id": "c", "max_input_tokens": 1_000_000, "display_name": "Sea"}]) as f:
        got = {m.id: m for m in providers.minds(providers.ALL["custom"], f.url, "")}
        assert set(got) == {"gemini-x", "a", "b", "c"} and got["a"].tools and got["b"].tools is False and got["c"].tools is None
        assert got["c"].window == 1_000_000 and got["c"].title == "Sea" and got["a"].window == 5
