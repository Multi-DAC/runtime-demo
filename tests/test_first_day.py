"""The first day: what the setup asks and says, the hello, and what can be seen and set on the page."""
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import here  # noqa: E402, F401
import test_setup  # noqa: E402
from body import boot, habits, main, outcomes, overview, parts, paths, projects, scheduler, settings, skills, store  # noqa: E402
from body.state import State  # noqa: E402
from test_channels import _page, _sign_in  # noqa: E402

RUNTIME = Path(__file__).resolve().parent.parent
S, _machine, _typing = test_setup.S, test_setup._machine, test_setup._typing


# ------------------------------------------------------------------ the setup
def test_a_newcomer_is_asked_little_and_told_what_was_taken():
    asked = lambda said: {w.split("]")[0] for w in said.getvalue().split("[")[1:]}                     # noqa: E731
    with _machine() as (d, said), mock.patch.object(S.getpass, "getpass", lambda q: ""), mock.patch.object(S.subprocess, "call", lambda a, **k: 0), \
            _typing("y", "stub", str(d / "home"), "Robin", "Sam", "", "", "", ""):
        ask = S.Asker(everything=False)
        assert S.steps(ask) == 0
        assert asked(said) >= {"understood", "engine", "home", "agent", "operator", "channels", "backup", "autostart", "start"} and "programs" not in asked(said), asked(said)
        out = said.getvalue()
        assert paths.from_file()["AGENT_CHANNELS"] == "page" and out.count(ask.passphrase) == 2                 # when it is made, and at the end
        for want in ("http://127.0.0.1:8377", "It has no model yet", "channels=page,telegram", "import_memory.py", "Left at default", "--all", "No backup yet", "--set backup=FOLDER"):
            assert want in out.split("Done.")[1], want
        with mock.patch.dict(os.environ, {"AGENT_ENGINE": "claude_code"}):
            assert "writes to you first" in "\n".join(S.what_next(ask, False)) and "writes to you first" not in out
        assert ask.passphrase not in (d / ".env").read_text(encoding="utf-8") + (d / "keys" / "a.env").read_text(encoding="utf-8")
    with _machine() as (d, said), mock.patch.object(S.getpass, "getpass", lambda q: ""), _typing("page", "n"):
        S.the_channels(S.Asker(everything=True))
        assert "programs" in asked(said)


def test_an_engine_that_has_no_usual_mind_is_asked_for_it():
    from body.engines.base import Engine
    with _machine() as (d, said), mock.patch.object(Engine, "offers", classmethod(lambda cls, start: [("big", ""), ("small", "")])), _typing("small"):
        ask = S.Asker(everything=False)
        got = S.the_minds(ask, "claude_code")
        assert got["AGENT_SELF_MODEL"] == got["AGENT_HOUSEKEEPING_MODEL"] == "small" and any("background jobs" in t for t in ask.taken), (got, ask.taken)


def test_the_page_is_opened_once_it_answers():
    import webbrowser
    import httpx
    with _machine() as (d, said), mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
        settings.save({"AGENT_CHANNELS": "page", "AGENT_PAGE_PORT": "8399"})
        seen, answers = [], iter([httpx.ConnectError("not yet"), SimpleNamespace(status_code=200)])

        def get(at, timeout):
            got = next(answers)
            if isinstance(got, Exception):
                raise got
            return got
        with mock.patch.object(httpx, "get", get), mock.patch.object(webbrowser, "open", lambda at: seen.append(at) or True), mock.patch.object(S.time, "sleep", lambda s: None):
            assert S.open_page(S.Asker()) and seen == ["http://127.0.0.1:8399"]
        with mock.patch.object(webbrowser, "open", lambda at: seen.append(at)):
            assert not S.open_page(S.Asker(auto=True)) and not S.open_page(S.Asker(), wait_s=0) and len(seen) == 1 and "Nothing answers" in said.getvalue()
            settings.save({"AGENT_CHANNELS": "none"})
            assert not S.open_page(S.Asker()) and len(seen) == 1


# ------------------------------------------------------------------ the hello
@contextmanager
def _first(**env):
    d = Path(tempfile.mkdtemp()).resolve()
    (d / "home" / "memory").mkdir(parents=True)
    (d / "state").mkdir()
    with mock.patch.dict(os.environ, {"AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENGINE": "stub", "AGENT_ENV_FILE": "none", **env}):
        body = main.Body.__new__(main.Body)
        body.cfg, body.channels, body.session = SimpleNamespace(state_dir=d / "state", home=d / "home"), ["page"], SimpleNamespace(state={})
        yield body, d / "home", d / "state", lambda: store.read_json(d / "state" / "wakeups.json", [])


def test_on_its_first_day_the_agent_writes_first_and_only_once():
    with _first() as (body, home, state, wakes):
        body.greet()
        (w,) = wakes()
        assert w["id"] == "first"
        (due,) = scheduler.Scheduler([], state)._due_wakeups(datetime.now() + timedelta(minutes=1))
        assert due.prompt.startswith("This is the first time that you wake") and "send_message" in due.prompt and "You asked to be woken" not in due.prompt and due.wake["first"]
        body.greet()
        assert wakes() == []


def test_who_has_lived_already_says_no_hello():
    def spoke(home, state):
        with State(state) as db:
            db.conn.execute("INSERT INTO inbox (received, sender, text, channel) VALUES ('2026-12-31T08:00:00', 'Operator', 'hi', 'page')")
            db.conn.commit()
    for before in (lambda home, state: (home / "memory" / "handoff.md").write_text("x"), lambda home, state: (home / "memory" / "2026-01-01.md").write_text("x"),
                   lambda home, state: (state / "sessions.jsonl").write_text("{}\n"), spoke, lambda home, state: (home / "parts.json").write_text('{"*": {"first_talk": false}}')):
        with _first() as (body, home, state, wakes):
            before(home, state)
            body.greet()
            assert wakes() == []
    with _first() as (body, home, state, wakes):
        body.channels = []                                   # nobody would hear it
        body.greet()
        assert wakes() == []


def test_what_a_first_talk_is_for_is_said_until_the_first_handoff():
    with _first() as (body, home, state, wakes):
        assert boot.FIRST_DAYS in boot.compose()
        (home / "parts.json").write_text('{"*": {"first_talk": false}}', encoding="utf-8")
        assert boot.FIRST_DAYS not in boot.compose()
        (home / "parts.json").unlink()
        (home / "memory" / "handoff.md").write_text("Sam keeps bees.", encoding="utf-8")
        assert boot.FIRST_DAYS not in boot.compose() and "Sam keeps bees." in boot.compose()


# ------------------------------------------------------------------ seen and set on the page
def test_skills_are_taken_put_aside_and_brought_back_on_the_page():
    with _page(AGENT_PAGE_KEY="k" * 24) as (c, web, home), mock.patch.dict(os.environ, {"AGENT_STATE_DIR": str(c.state_dir), "AGENT_ENGINE": "claude_code"}):
        me = _sign_in(web)
        do = lambda what, name: web.post("/api/skill", json={"do": what, "name": name}, headers=me)                       # noqa: E731
        d = home / skills.DRAFTS / "weekly-report"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(skills.written("weekly-report", "When the report is due.", "1. Run fetch.py \u202e", {"seen": "2026-12-01 09:00"}), encoding="utf-8")
        (d / "fetch.py").write_text("print(1)")
        got = web.get("/api/skills", headers=me).json()
        assert [x["name"] for x in got["drafts"]] == ["weekly-report"] and not got["drafts"][0]["change"] and got["live"] == got["aside"] == []
        one = web.get("/api/skill", params={"where": "drafts", "name": "weekly-report"}, headers=me).json()
        assert one["beside"] == ["fetch.py"] and "<U+202E>" in one["text"]                          # nothing in it can look like something else
        assert do("take", "weekly-report").json()["done"] == "weekly-report taken" and not d.exists()
        assert do("aside", "weekly-report").status_code == 200 and web.get("/api/skills", headers=me).json()["aside"][0]["name"] == "weekly-report"
        assert do("back", "weekly-report").status_code == 200 and [s.name for s in skills.live(home)] == ["weekly-report"]
        for what, name in (("take", "weekly-report"), ("aside", "../memory"), ("dance", "weekly-report"), ("back", "")):
            assert do(what, name).status_code == 404, (what, name)
        for where, name in (("live", "../../memory"), ("memory", "x"), ("live", "")):
            assert web.get("/api/skill", params={"where": where, "name": name}, headers=me).status_code == 404
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(skills.written("weekly-report", "Better.", "1. Go", {"seen": "x"}), encoding="utf-8")
        assert web.get("/api/skills", headers=me).json()["drafts"][0]["change"] and do("take", "weekly-report").status_code == 409         # the one in use is not written over
        log = next((home / "memory").glob("????-??-??.md")).read_text(encoding="utf-8")
        assert log.count("skills: by Operator, on the page") == 3
        for path in ("/api/skills", "/api/state", "/api/skill?where=live&name=weekly-report"):
            assert web.get(path, headers={"Authorization": "Bearer " + "k" * 24}).status_code == 403
        for path in ("/api/skill", "/api/set"):
            assert web.post(path, json={}, headers={"Authorization": "Bearer " + "k" * 24}).status_code == 403


def test_how_it_is_and_what_can_be_set_stands_on_the_page():
    with _machine(AGENT_ENGINE="claude_code") as (d, said), _page() as (c, web, home), mock.patch.dict(os.environ, {"AGENT_STATE_DIR": str(c.state_dir)}):
        settings.save({"AGENT_ENGINE": "claude_code", "AGENT_CHANNELS": "page", "AGENT_STATE_DIR": str(c.state_dir), "AGENT_HOME": str(home)})
        me = _sign_in(web)
        put = lambda what, value, which="": web.post("/api/set", json={"what": what, "value": value, "which": which}, headers=me)        # noqa: E731
        (home / "AGENTS.md").write_text("# Robin\n\nYou are Robin.", encoding="utf-8")
        (c.state_dir / "body.log").write_text(f"2020-01-01 10:00:00,1 ERROR body: old\n{datetime.now():%Y-%m-%d %H:%M:%S},1 INFO body: fine\n{datetime.now():%Y-%m-%d %H:%M:%S},1 ERROR body: new\n")
        with State(c.state_dir) as db:
            db.set("trouble page", "the port is taken")
        got = web.get("/api/state", headers=me).json()
        assert got["name"] == "Robin" and "unread" not in got and got["mind"]["minds"] and got["day"]["limit"] == "0" and len(got["lately"]) == 1, got
        assert got["channels"] == [{"label": "Local page", "trouble": "the port is taken", "approves": True}] and all(p["on"] for p in got["parts"]["rows"])
        assert got["lasting"] == {"projects": [], "side": [], "owes": [], "expects": [], "record": "", "unsure": []}
        projects.note(home, "The Kiln", "goal", "No cracks.")
        outcomes.expect(home, "The roof stays dry.", "+30d", 80)
        outcomes.promise(home, "Send the plan of the roof.")
        row = web.get("/api/state", headers=me).json()["lasting"]
        assert row["projects"] == [["The Kiln", "No cracks."]] and row["expects"][0][1] == "The roof stays dry." and row["owes"] == [["no day", "Send the plan of the roof."]]
        assert put("mind", "fable").status_code == 200 and "fable" in settings.chosen(c.state_dir, "model")["model"] and "fable" in parts.mind()
        assert put("effort", "low").status_code == 200 and put("limit", "2M").status_code == 200 and put("part", "off", "timeline").status_code == 200
        got = web.get("/api/state", headers=me).json()
        assert got["mind"]["effort"] == "low" and got["day"]["limit"] == "2M" and [p["name"] for p in got["parts"]["rows"] if not p["on"]] == ["timeline"]
        assert paths.ruled("AGENT_DAY_TOKENS") == "2M" and list(json.loads((home / "parts.json").read_text())) == [parts.mind()]
        assert got["day"]["quiet"] == "23-8" and put("quiet", "22 - 9:00").status_code == 200 and web.get("/api/state", headers=me).json()["day"]["quiet"] == "22-9"
        usual, at = SimpleNamespace(quiet_start=23, quiet_end=8), lambda h: main.in_quiet_hours(usual, datetime(2026, 12, 31, h))             # noqa: E731
        assert [h for h in range(24) if not at(h)] == list(range(9, 22))                # at once, with no new start
        assert put("quiet", "1-5").status_code == 200 and [h for h in range(24) if at(h)] == [1, 2, 3, 4]
        assert put("quiet", "0-0").status_code == 200 and not any(map(at, range(24)))
        for what, value, which in (("quiet", "late", ""), ("quiet", "23-25", ""), ("mind", "nobody", ""), ("effort", "much", ""), ("limit", "lots", ""), ("part", "off", "nothing"), ("home", "/", ""), ("limit", "-1", "")):
            assert put(what, value, which).status_code == 400, what
        (home / "parts.json").write_text("{broken", encoding="utf-8")
        assert put("part", "on", "timeline").status_code == 400 and (home / "parts.json").read_text(encoding="utf-8") == "{broken"
        assert put("mind", "").status_code == 200 and put("effort", "").status_code == 200 and not list(c.state_dir.glob("[em]*.json"))
        assert "by Operator, on the page: the day's limit is 2,000,000 tokens" in next((home / "memory").glob("????-??-??.md")).read_text(encoding="utf-8")


def test_one_thing_that_cant_be_read_hides_no_other():
    with _first() as (body, home, state, wakes), mock.patch.object(overview, "_day", side_effect=OSError("the disk is away")):
        got = overview.look(state, home)
        assert got["day"] is None and "the disk is away" in got["unread"] and got["parts"]["rows"] and got["name"] == "Agent"


def test_the_page_sets_text_as_text():
    """What the agent writes could come from anybody. It is built node by node, and nothing in the page takes markup."""
    js = (RUNTIME / "body" / "channels" / "page_files" / "page.js").read_text(encoding="utf-8")
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "Function("):
        assert word not in js, word
    assert "https?:" in js and "javascript:" not in js and 'rel = "noopener noreferrer"' in js


def test_the_agent_knows_what_is_set_on_the_page():
    """Asked not to write before nine, it once sent its person to edit a file, for it didn't know of the page."""
    from memory_mcp import server
    d = Path(tempfile.mkdtemp())
    with mock.patch.object(paths, "ENV_FILE", d / ".env"), mock.patch.dict(os.environ, {"AGENT_HOME": str(d), "AGENT_STATE_DIR": str(d), "AGENT_KEYS_FILE": str(d / "keys")}):
        settings.save({"AGENT_CHANNELS": "page", "QUIET_START_HOUR": "22", "QUIET_END_HOUR": "9", "AGENT_DAY_TOKENS": "2M"})
        said = next(x for x in server.body_status().splitlines() if x.startswith("Operator's to set"))
    assert "on the page under Settings" in said and "2,000,000" in said and "from 22:00 to 9:00" in said, said
