"""scripts/setup.py, with a made-up person at the keyboard and made-up programs, servers and bots."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks"), str(RUNTIME / "tests")]

from body import machine, paths, settings  # noqa: E402
from body.engines.base import Engine  # noqa: E402
from body.engines.claude_code import ClaudeCode  # noqa: E402
from body.engines.codex import Codex  # noqa: E402
from body.engines.qwen import Qwen  # noqa: E402
from here import WINDOWS, program, python  # noqa: E402

spec = importlib.util.spec_from_file_location("setup_script", RUNTIME / "scripts" / "setup.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
BARE = """
import importlib.util, os, subprocess, sys
spec = importlib.util.spec_from_file_location("setup_script", sys.argv[1])
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
ran = []
S.VENV, S.PY = S.Path(sys.argv[2], "venv"), S.Path(sys.argv[2], "venv", "python")
def call(args, **k):
    env = k.get("env") or os.environ
    ran.append((" ".join(map(str, args[1:4])), "TELEGRAM_BOT_TOKEN" in env))
    return 0
S.subprocess.call = call
S.sys.exit = lambda code=0: None
print(S.main(["--auto", "--set", "understood=yes"]), ran, sorted(m for m in ("httpx", "mcp") if m in sys.modules))
"""
TOKEN = "123456789:" + "AAbbCCddEEffGGhhIIjjKKllMMnnOOppQQr"


@contextlib.contextmanager
def _machine(**env):
    """A computer on which nothing is set up. Its .env, home and state are thrown away."""
    d = Path(tempfile.mkdtemp())
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("AGENT_", "TELEGRAM_", "DISCORD_", "EMAIL_"))}
    clean |= {"AGENT_ENV_FILE": str(d / ".env"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_KEYS_FILE": str(d / "keys" / "a.env"), "RUNTIME_TESTS_RUNNING": "1", **env}
    said = io.StringIO()
    with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(paths, "ENV_FILE", d / ".env"), contextlib.redirect_stdout(said):
        paths._dotenv.cache_clear()
        # what is installed on the computer that runs the tests is nobody's business
        with mock.patch.object(Engine, "here", classmethod(lambda cls, exe="": [str(x) for x in cls.places if Path(x).parent.name == "made-up" and Path(x).exists()][:1])):
            yield d, said
    paths._dotenv.cache_clear()


def _stops(f, *a, **k) -> str:
    try:
        f(*a, **k)
    except S.Stop as e:
        return str(e)
    raise AssertionError("it went on")


def _typing(*lines):
    left = list(lines)

    def line(prompt=""):
        print(prompt)
        if not left:
            raise EOFError
        return left.pop(0)
    return mock.patch("builtins.input", line)


def test_settings_are_put_in_with_the_comments_kept():
    was = "# about\nA=1\n#B=example\n# C=not me\nD = old # why\n"
    now = settings.with_settings(was, {"A": "2", "B": "C:\\x y", "D": "a#b", "E": "it's", "F": " x "})
    assert now == "# about\nA=2\nB=C:\\x y\n# C=not me\nD=a#b\nE=it's\nF=\" x \"\n", now
    read = {m[1]: (m[3] if m[2] else m[4] or "") for ln in now.splitlines() if (m := paths._LINE.fullmatch(ln)) and m[1]}
    assert read == {"A": "2", "B": "C:\\x y", "D": "a#b", "E": "it's", "F": " x "}, read
    assert settings.with_settings("A=1\r\nB=2\r\n", {"B": "3"}) == "A=1\nB=3\n" and settings.with_settings("", {"A": "1"}) == "A=1\n"
    assert settings.with_settings("#A=1\nA=2\n", {"A": "3"}) == "#A=1\nA=3\n"          # the one that counts
    assert "line break" in _stops(S.save, {"A": "1\nTELEGRAM_CHAT_ID=7"}) and not paths.ENV_FILE.exists()


def test_the_first_setup_ends_with_the_file_that_the_cli_reads():
    """Claude Code reads a file of its own that points to AGENTS.md. It is written in the very step that looks for it."""
    for engine, boot, folder in (("claude_code", "CLAUDE.md", ".claude"), ("codex", "AGENTS.md", ".agents")):
        d = Path(tempfile.mkdtemp())
        (d / "home" / ".claude" / "skills" / "a").mkdir(parents=True)
        (d / "home" / ".claude" / "skills" / "a" / "SKILL.md").write_text("---\nname: a\ndescription: b\n---\nc", encoding="utf-8")
        (d / "home" / "AGENTS.md").write_text("# Robin\n", encoding="utf-8")
        env = {**os.environ, "AGENT_ENV_FILE": "none", "AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENGINE": engine, "AGENT_CHANNELS": "none",
               "AGENT_PROGRAM": "", "CODEX_HOME": str(d / "codex")}
        for args in (["--check"], []):
            out = subprocess.run([sys.executable, str(RUNTIME / "scripts" / "configure.py"), *args], env=env, capture_output=True, text=True, encoding="utf-8").stdout
            assert "TO DO    there is no" not in out and "engine   " + engine in out, out
        assert (d / "home" / boot).is_file() and (d / "home" / folder / "skills" / "a" / "SKILL.md").is_file() and "skills   1 in" in out, out


def test_the_whole_way_without_a_mind():
    with _machine() as (d, said):
        ask = S.Asker({"understood": "yes", "engine": "stub", "home": str(d / "home"), "agent": "Robin", "operator": "Sam", "telegram": "no"}, auto=True)
        real, ran = subprocess.call, []
        with mock.patch.object(S.subprocess, "call", lambda a, **k: ran.append(a) or real(a, stdout=subprocess.DEVNULL, **k)):
            assert S.steps(ask) == 0
        assert [Path(a[1]).name for a in ran] == ["configure.py"]                    # nothing was started that nobody asked for
        got = paths.from_file()
        assert got["AGENT_ENGINE"] == "stub" and got["AGENT_HOME"] == str(d / "home") and got["AGENT_SERVICE"] == "Robin", got
        assert "# --- Rhythm" in (d / ".env").read_text(encoding="utf-8") and not list(d.glob("*.new"))
        if not WINDOWS:
            assert (d / ".env").stat().st_mode & 0o777 == 0o600 and (d / "home").stat().st_mode & 0o777 == 0o700
        boot = (d / "home" / "AGENTS.md").read_text(encoding="utf-8")
        assert "You are Robin" in boot and "Sam is \"Operator\"" in boot and "{" not in boot
        log = subprocess.run([machine.GIT, "-C", str(d / "home"), "log", "--name-only", "--format=%an"], capture_output=True, text=True).stdout
        assert log.split() == ["Agent", ".gitignore", "AGENTS.md"], log
        # and once more: the answers are the ones given, and the first page is left alone
        (d / "home" / "AGENTS.md").write_text("mine\n", encoding="utf-8")
        with mock.patch.object(S.subprocess, "call", lambda a, **k: real(a, stdout=subprocess.DEVNULL, **k)):
            assert S.steps(S.Asker({"understood": "yes"}, auto=True)) == 0
        assert paths.from_file() == got and (d / "home" / "AGENTS.md").read_text(encoding="utf-8") == "mine\n"


def test_the_first_locked_copy_is_made_at_once_and_opens_with_what_was_shown():
    from body import backup
    with _machine() as (d, said), mock.patch.object(S.getpass, "getpass", lambda q: ""):
        home, safe = d / "home", d / "safe"
        S.save(S.the_home(S.Asker({"home": str(home), "agent": "Robin", "operator": "Sam"}, auto=True)))
        for bad in (home, home / "x", S.RUNTIME / "copies"):
            assert "apart" in _stops(S.the_copies, S.Asker({"backup": str(bad)}, auto=True)), bad
        S.the_copies(S.Asker(auto=True))
        assert "there is no backup" in said.getvalue() and not paths.from_file().get("AGENT_BACKUP_TO")
        ask = S.Asker()
        with _typing(f'"{safe}"'):
            S.the_copies(ask)
        [first] = safe.iterdir()
        assert backup.look(first, ask.copies) > 2 and ask.copies in said.getvalue() and "same disk" in said.getvalue()
        env = (d / ".env").read_text(encoding="utf-8")
        assert ask.copies not in env and paths.from_file()["AGENT_BACKUP_TO"] == str(safe) and paths.from_file()["AGENT_BACKUP_PASSPHRASE"] == ask.copies
        assert any(ask.copies in row and str(safe) in row for row in S.what_next(ask, False))
        again = S.Asker()                                              # once more: the same passphrase, or the older copies could not be opened
        with _typing(""):
            S.the_copies(again)
        assert not again.copies and len(list(safe.iterdir())) == 1 and paths.from_file()["AGENT_BACKUP_PASSPHRASE"] == ask.copies
        (d / "a file").write_text("x", encoding="utf-8")
        assert "no backup could be made" in _stops(S.the_copies, S.Asker({"backup": str(d / "a file")}, auto=True))
        S.the_copies(S.Asker({"backup": "none"}, auto=True))
        assert not paths.from_file().get("AGENT_BACKUP_TO")


def test_nothing_happens_without_a_yes():
    with _machine() as (d, _):
        assert _stops(S.steps, S.Asker(auto=True)) == "nothing was changed"
        with _typing(""):
            assert _stops(S.steps, S.Asker()) == "nothing was changed"
        with _typing():
            assert "nobody to answer" in _stops(S.steps, S.Asker())
        assert not (d / ".env").exists() and not (d / "home").exists()
        ask = S.Asker(auto=True)
        assert ask.yes("x", "?", True) and not ask.yes("x", "?", True, acts=True)      # --auto starts and installs nothing


def test_the_home_is_not_where_the_agent_could_reach_the_body():
    with _machine() as (d, _):
        for where in (S.RUNTIME, S.RUNTIME / "home", S.RUNTIME.parent, Path.home()):
            assert _stops(S.the_home, S.Asker({"home": str(where)}, auto=True)), where


def test_a_program_that_is_missing_is_installed_only_on_a_yes():
    d = Path(tempfile.mkdtemp()) / "made-up"
    d.mkdir()
    ran = []

    def install(command):
        ran.append(command)
        program(d, "codex", "codex 1.2.3")
        return 0
    with _machine() as (_, said), mock.patch.object(Codex, "places", (d / ("codex.cmd" if WINDOWS else "codex"),)), \
            mock.patch.object(machine, "which", lambda n: str(d / n) if n in ("winget", "brew", "npm") else ""), \
            mock.patch.object(S, "run_installer", install), mock.patch.object(Codex, "version", classmethod(lambda cls, exe="": "1.2.3")), \
            mock.patch.object(Codex, "signed_in", classmethod(lambda cls, s: True)):
        for ask in (S.Asker(auto=True), S.Asker({"install": "no"})):
            assert "without" in _stops(S.a_program, ask, "codex") and not ran
        S.a_program(S.Asker({"install": "yes"}), "codex")
        assert ran == [["winget", "install", "--id", "OpenAI.Codex", "-e", "--source", "winget"] if WINDOWS else ["script", Codex.script]], ran
        assert "codex" in said.getvalue()


def test_each_system_has_its_own_ways_to_install():
    def ways(e, windows, *there):
        with mock.patch.object(machine, "WINDOWS", windows), mock.patch.object(machine, "which", lambda n: n if n in there else ""):
            return [w[1][:3] for w in S.ways_to_install(e)]
    assert ways(ClaudeCode, True, "winget", "npm") == [["winget", "install", "--id"]]
    assert ways(ClaudeCode, True) == []
    assert ways(ClaudeCode, False, "brew") == [["script", "https://claude.ai/install.sh"], ["brew", "install", "--cask"]]
    assert ways(Qwen, False, "npm", "brew") == [["brew", "install", "qwen-code"], ["npm", "install", "-g"]]


def test_an_install_script_is_run_whole_or_not_at_all():
    import httpx
    from body.machine import BASH
    if not BASH:
        return
    seen = []

    def get(body, url="https://x.example/install.sh"):
        return lambda *a, **k: httpx.Response(200, text=body, request=httpx.Request("GET", url))
    with _machine(), mock.patch.object(S.subprocess, "call", lambda a, env=None: seen.append((a[0], Path(a[1]).read_text())) or 0):
        with mock.patch.object(httpx, "get", get("<html>sorry</html>")):
            assert "not a script" in _stops(S.run_installer, ["script", "https://x.example/install.sh"]) and not seen
        with mock.patch.object(httpx, "get", get("#!/bin/sh\necho hi\n", "http://x.example/install.sh")):
            assert "not a script" in _stops(S.run_installer, ["script", "https://x.example/install.sh"]) and not seen
        with mock.patch.object(httpx, "get", get("#!/bin/sh\necho hi\n")):
            assert S.run_installer(["script", "https://x.example/install.sh"]) == 0 and seen == [("sh", "#!/bin/sh\necho hi\n")]


def test_a_long_list_is_narrowed_by_typing():
    rows = [(f"maker/model-{n}", "") for n in range(60)] + [("other/one", "The One")]
    with _machine() as (_, said):
        for typed, got in ((["2"], "maker/model-1"), (["maker/model-59"], "maker/model-59"), (["the one", "1"], "other/one"), ([""], "other/one"),
                           (["99", "n", "zzz", "n", "3"], "maker/model-2"), (["my-own", "y"], "my-own")):
            with _typing(*typed):
                assert S.Asker().pick("mind", "Which?", rows, "other/one", others=True) == got, typed
        assert "36 more" in said.getvalue()


# ------------------------------------------------------------------ Telegram
class _Bot:
    def __init__(self, rounds, hook=""):
        self.rounds, self.hook, self.calls, self.sent = list(rounds), hook, [], []

    def call(self, tg, method, **params):
        self.calls.append((method, params))
        if method == "getUpdates":
            return self.rounds.pop(0) if self.rounds and params.get("timeout") else []
        return {"getMe": {"username": "robin_bot"}, "getWebhookInfo": {"url": self.hook}}.get(method, True)


def _said(uid, text, chat=42, kind="private"):
    return {"update_id": uid, "message": {"text": text, "chat": {"id": chat, "type": kind}, "from": {"id": 42, "first_name": "Sam"}}}


def _telegram(bot, *typed, **given):
    from body.channels.telegram import Telegram
    with mock.patch.object(Telegram, "_call", lambda tg, m, within=None, **p: bot.call(tg, m, **p)), _typing(*typed), \
            mock.patch.object(Telegram, "send", lambda tg, text: bot.sent.append((tg.chat_id, text)) or (True, "")), \
            mock.patch.object(S.getpass, "getpass", lambda q: TOKEN), mock.patch.object(S.secrets, "randbelow", lambda n: 311_111):
        return S.telegram(S.Asker(given), wait_s=2)


def test_only_whoever_sees_the_number_becomes_operator():
    with _machine() as (_, said):
        bot = _Bot([[_said(1, "hello", 666), _said(2, "123456", 666)], [_said(3, "411111", -100, "supergroup")], [_said(4, " 411111 ")]])
        assert _telegram(bot) == {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "42"}
        assert bot.sent == [("42", "This is your agent's runtime. Your agent can hear you now.")]
        assert bot.calls[-1] == ("getUpdates", {"offset": 5, "timeout": 0})            # the number is not left for the agent to read
        assert "411111" in said.getvalue() and TOKEN not in said.getvalue()
    with _machine():
        assert "did not come" in _stops(_telegram, _Bot([[_said(1, "hello", 666)]] * 3))


def test_a_bot_that_someone_else_holds_is_not_used():
    with _machine() as (_, said):
        assert "only one program" in _stops(_telegram, _Bot([], hook="https://evil.example/x"), "")
        assert "https://evil.example/x" in said.getvalue() and "/revoke" in said.getvalue()


def test_a_group_can_not_be_operator():
    with _machine():
        assert "your own number" in _stops(_telegram, _Bot([]), chat="-100123")
        assert _telegram(_Bot([]), chat="42")["TELEGRAM_CHAT_ID"] == "42"


# ------------------------------------------------------------------ the other channels
class _Far:
    """What a channel's service does: it writes down what is sent, and gives what was written there."""

    def __init__(self, rounds):
        self.rounds, self.sent = list(rounds), []

    def patch(self, kind):
        from body.channels.base import Heard
        return mock.patch.multiple(kind, check=lambda ch: "robin", send=lambda ch, text: self.sent.append(text) or (True, ""),
                                   listen=lambda ch, mark: self.rounds.pop(0) if self.rounds and mark is not None or self.rounds and self.sent else [],
                                   read=lambda ch, raw: Heard(ref="1", text=raw))


def _code(n=311_111):
    return mock.patch.object(S.secrets, "randbelow", lambda _: n)


def test_a_channel_is_kept_when_the_one_at_its_end_sees_this_screen():
    from body import channels
    from body.state import State
    kind = channels.find("discord")
    with _machine() as (d, said), _code(), mock.patch.object(S.getpass, "getpass", lambda q: "disc-token-4711"), _typing("discord", "42"):
        far = _Far([[("5", "who is this?")], [("6", "it is 411111"), ("7", None)]])
        with far.patch(kind):
            S.the_channels(S.Asker(), wait_s=5)
        got = paths.from_file()
        assert got["AGENT_CHANNELS"] == "discord" and got["DISCORD_USER_ID"] == "42" and got["DISCORD_BOT_TOKEN"] == "disc-token-4711"
        assert "411111" in said.getvalue() and not any("411111" in t for t in far.sent) and "4711-" not in said.getvalue()
        assert "disc-token" not in (d / ".env").read_text(encoding="utf-8") + said.getvalue()
        with State(d / "state") as db:
            assert db.get("heard discord") == "7"                                  # the agent does not find the number in its inbox
        with _typing("discord", ""):                                               # a second time: it is offered as it stands
            S.the_channels(S.Asker(), wait_s=1)
        assert paths.from_file()["AGENT_CHANNELS"] == "discord"
    with _machine(), mock.patch.object(S.getpass, "getpass", lambda q: "t"), _typing("discord", "43"), _Far([[("5", "hello")]]).patch(kind):
        assert "did not come" in _stops(S.the_channels, S.Asker(), wait_s=1) and "DISCORD_USER_ID" not in paths.from_file()


def test_channels_that_are_not_there_or_not_wanted():
    from body import channels
    with _machine():
        assert "no channel called fax" in _stops(S.the_channels, S.Asker({"channels": "telegram,fax"}))
        S.the_channels(S.Asker({"channels": "none"}, auto=True))
        assert paths.from_file()["AGENT_CHANNELS"] == "none" and channels.chosen() == []
    with _machine(EMAIL_PASSWORD="secret-word"), mock.patch.object(channels.find("email"), "check", lambda ch: "x"):
        given = {"channels": "email", "EMAIL_ADDRESS": "a@x.example", "EMAIL_IMAP": "i", "EMAIL_SMTP": "s", "EMAIL_OPERATOR": "me@x.example"}
        assert "EMAIL_TRUSTS" in _stops(S.the_channels, S.Asker(given, auto=True))
        S.the_channels(S.Asker(given | {"EMAIL_TRUSTS": "mx.x.example"}, auto=True))
        assert channels.settings("email")["EMAIL_TRUSTS"] == "mx.x.example" and channels.chosen() == ["email"]


def test_the_pages_passphrase_is_shown_once_and_not_kept():
    from body.channels import page, settings
    with _machine() as (d, said), mock.patch.object(S.getpass, "getpass", lambda q: ""), _typing("page", "y"):
        S.the_channels(S.Asker())
        have = settings("page")
        word = said.getvalue().partition("Your passphrase:")[2].split()[0]
        assert len(word) == 23 and page.fits(word, have["AGENT_PAGE_SECRET"]) and not page.fits("x", have["AGENT_PAGE_SECRET"]) and len(have["AGENT_PAGE_KEY"]) > 30
        kept = "".join(p.read_text(encoding="utf-8") for p in d.rglob("*env*") if p.is_file())
        assert word not in kept and have["AGENT_PAGE_KEY"] not in said.getvalue()
    with _machine(), mock.patch.object(S.getpass, "getpass", lambda q: "short"):
        assert "12 characters" in _stops(S.the_page, S.Asker())


# ------------------------------------------------------------------ the standalone engine
def test_an_api_is_asked_whether_it_takes_the_key():
    from fake_model import Fake
    models = [{"id": "big", "context_length": 200_000}, {"id": "small", "context_length": 100_000}]
    with Fake(models=models) as f, _machine() as (d, said), mock.patch.object(S.getpass, "getpass", lambda q: "sk-secret-4711-4711"):
        ask = S.Asker({"provider": "custom", "url": f.url, "model": "big", "fallback": "none", "background": "small", "day": "3M"})
        os.environ["AGENT_ENGINE"] = "direct"
        new = {"AGENT_ENGINE": "direct"} | S.an_api(ask)
        new |= S.the_minds(ask, "direct")
        S.save(new)
        got = paths.from_file()
        assert "AGENT_API_KEY" in os.environ["AGENT_FROM_ENV_FILE"].split(",")      # so that no breath is given it
        assert got["AGENT_API_KEY"] == "sk-secret-4711-4711" and got["AGENT_SELF_MODEL"] == "big" and got["AGENT_FALLBACK_MODEL"] == "" and \
            got["AGENT_HOUSEKEEPING_MODEL"] == "small" and got["AUTOCOMPACT"] == "150000" and got["AGENT_DAY_TOKENS"] == "3M", got
        assert "The key works" in said.getvalue() and "200,000" in said.getvalue() and "4711" not in said.getvalue(), said.getvalue()
        # only another key
        with mock.patch.object(S.getpass, "getpass", lambda q: "sk-other-key-0815"):
            assert S.only_the_key(S.Asker()) == 0
        text = (d / ".env").read_text(encoding="utf-8")
        assert "4711" not in text and "0815" not in text and "sk-other-key-0815" in (d / "keys" / "a.env").read_text(encoding="utf-8")
        now = paths.from_file()
        assert now.pop("AGENT_API_KEY") == "sk-other-key-0815" and now.items() <= got.items()


def test_keys_that_lie_in_the_runtime_are_moved_out_of_it():
    with _machine() as (d, _):
        (d / ".env").write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID=42\n", encoding="utf-8")
        S.save({"AGENT_ENGINE": "stub"})
        assert TOKEN not in (d / ".env").read_text(encoding="utf-8") and paths.from_file()["TELEGRAM_BOT_TOKEN"] == TOKEN
        if not WINDOWS:
            assert (d / "keys").stat().st_mode & 0o777 == 0o700 and (d / "keys" / "a.env").stat().st_mode & 0o777 == 0o600


def test_a_key_that_is_refused_is_not_saved():
    import httpx
    from body.direct import providers

    def no(*a):
        r = httpx.Response(401, request=httpx.Request("GET", "https://x.example"))
        raise httpx.HTTPStatusError("401", request=r.request, response=r)
    with _machine(AGENT_API_PROVIDER="anthropic") as (d, said), mock.patch.object(S.getpass, "getpass", lambda q: "sk-wrong"), \
            mock.patch.object(providers, "minds", no):
        assert "refuses that key" in _stops(S.a_key, S.Asker(), providers.ALL["anthropic"]) and not (d / ".env").exists()


# ------------------------------------------------------------------ before there is a virtual environment
def test_packages_are_pinned_and_put_in_once():
    d = Path(tempfile.mkdtemp())
    ran = []

    def call(args, **kw):
        ran.append(args)
        if "venv" in args:
            (d / "bin").mkdir(parents=True, exist_ok=True)
            (d / "bin" / "python").write_text("")
        return 0
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(S, "VENV", d), mock.patch.object(S, "PY", d / "bin" / "python"), \
            mock.patch.object(S.subprocess, "call", call):
        S.packages(S.Asker({"voice": "yes"}, auto=True))
        assert ran[0][1:3] == ["-m", "venv"] and len(ran) == 3 and all("--require-hashes" in a for a in ran[1:]), ran
        assert [Path(a[-1]).name for a in ran[1:]] == ["base.txt", "voice.txt"]
        S.packages(S.Asker(auto=True))                     # what was chosen stays chosen, and nothing is fetched twice
        assert len(ran) == 3
        with mock.patch.object(S.sys, "version_info", (3, 11, 4)):
            assert "3.12 or newer" in _stops(S.packages, S.Asker(auto=True))
    for f in ("base", "voice", "recall"):
        text = (RUNTIME / "requirements" / f"{f}.txt").read_text(encoding="utf-8")
        pins = [ln for ln in text.splitlines() if ln and ln[0].isalnum()]
        assert pins and all("==" in ln for ln in pins) and text.count("--hash=sha256:") >= len(pins), f
    assert S.main(["--set", "x"]) == 2


def test_an_answer_that_fits_no_question_is_refused_before_anything_is_done():
    import re
    with _machine() as (d, said), mock.patch.object(S.subprocess, "call", lambda *a, **k: 1 / 0), mock.patch.object(S, "packages", lambda *a: 1 / 0):
        for given, words in (("engine=ollama", "engine=direct"), ("engin=stub", "is it engine?"), ("AGENT_API_KEY=x", "environment"), ("colour=red", "no question called colour")):
            assert S.main(["--auto", "--set", "understood=yes", "--set", given]) == 1
            assert words in said.getvalue().splitlines()[-1] and "Traceback" not in said.getvalue(), said.getvalue()
        assert "AGENT_NAME is not a setting of page; there are AGENT_PAGE_HOSTS, AGENT_PAGE_PORT" in _stops(S.steps, S.Asker({"understood": "yes", "channels": "page", "AGENT_NAME": "x"}, auto=True))
        assert S.unknown({"AGENT_PAGE_PORT": "1", "page": "yes", "engine": "Claude-Code"}) == S.unknown_settings({"channels": "page,slack", "AGENT_PAGE_PORT": "1", "SLACK_USER_ID": "U1"}) == ""
        assert not (d / ".env").exists()
    asked = set(re.findall(r'ask\.(?:yes|text|pick)\(\n?\s*"(\w+)"|\bone\("(\w+)"', Path(S.__file__).read_text(encoding="utf-8")))
    assert {a or b for a, b in asked} | {"chat"} == S.NAMES


def test_a_given_engine_keeps_the_others_from_being_looked_for():
    with _machine() as (d, said), mock.patch.object(S, "how_it_stands", lambda n: 1 / 0), mock.patch.object(S, "_likely", lambda: 1 / 0):
        ask = S.Asker({"understood": "yes", "engine": "stub", "home": str(d / "robin"), "AGENT_PAGE_PORT": "8999"}, auto=True)
        assert S.steps(ask) == 0
        out = said.getvalue()
        assert "AGENT_PAGE_PORT=8999" in (d / ".env").read_text(encoding="utf-8") and "http://127.0.0.1:8999" in out
        assert "It has no model yet" in out and "writes to you first" not in out, out


def test_a_folder_that_has_been_in_use_is_looked_through_before_its_first_commit():
    from body.machine import GIT
    with _machine() as (d, said):
        home = d / "robin"
        home.mkdir()
        (home / "id_rsa").write_text("-----BEGIN OPENSSH " + "PRIVATE KEY-----\n" + "b3BlbnNzaC1rZXktdjEAAAAA\n" * 8 + "-----END OPENSSH " + "PRIVATE KEY-----\n", encoding="utf-8")
        (home / "notes.md").write_text("ghp_" + "Ab1" * 12 + "\n", encoding="utf-8")
        (home / "plan.md").write_text("x\n", encoding="utf-8")
        S.the_home(S.Asker({"home": str(home), "agent": "Robin", "operator": "Sam"}, auto=True))
        names = subprocess.run([GIT, "-C", str(home), "ls-files"], capture_output=True, text=True).stdout.split()
        held = subprocess.run([GIT, "-C", str(home), "show", "HEAD:notes.md"], capture_output=True, text=True).stdout
        assert "plan.md" in names and "id_rsa" not in names and "ghp_" not in held and "NOTE  credentials: pulled" in said.getvalue(), (names, said.getvalue())


def test_the_first_steps_need_nothing_but_python():
    """Before the packages are in: Python alone, started from another folder, with nothing of the runtime on its path."""
    d = Path(tempfile.mkdtemp())
    (d / "venv").mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AGENT_", "PYTHONPATH"))} | {"TELEGRAM_BOT_TOKEN": TOKEN, "AGENT_ENV_FILE": str(d / ".env"), "AGENT_KEYS_FILE": str(d / "k.env")}
    p = subprocess.run([sys.executable, "-S", "-c", BARE, str(RUNTIME / "scripts" / "setup.py"), str(d)], cwd=d, env=env, capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-900:]
    last = p.stdout.strip().splitlines()[-1]
    assert last.startswith("0 [") and "-m pip" in last and "-m pip --disable-pip-version-check', True" not in last and last.endswith("[]"), p.stdout[-900:]


def test_who_asks_a_script_for_help_gets_it_and_nothing_else_happens():
    """Somebody who tries --help wants to know what it would do, and not to have it done."""
    import ast
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        d, procs = Path(tmp), {}
        env = {**os.environ, "AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_ENV_FILE": "none", "AGENT_ENGINE": "stub"}
        for f in sorted((RUNTIME / "scripts").glob("*.py")):
            procs[f] = subprocess.Popen([python(), "-B", str(f), "--help"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=tmp)
        for f, p in procs.items():
            said = p.communicate(timeout=90)[0].decode("utf-8", "replace")
            first = (ast.get_docstring(ast.parse(f.read_text(encoding="utf-8"))) or "").split("\n")[0]
            assert p.returncode == 0 and (first[:30] in said or "usage:" in said), (f.name, p.returncode, said[-400:])
        assert not list(d.iterdir()), list(d.rglob("*"))
