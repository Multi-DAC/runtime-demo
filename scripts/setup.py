"""Set this runtime up, one question at a time.   setup.cmd on Windows, sh setup.sh elsewhere (both find Python and come here)

Run it again whenever you like: what is set already is offered as the answer. Nothing is installed, signed in to or
started without a yes to that very thing.

    --all               ask about everything; else what few want to change is taken as it is, and named
    --key               only put in a new key for the model's API
    --set NAME=VALUE    answer a question beforehand (its name stands in brackets); as often as you like
    --auto              the usual answer to every other question. It never says yes to installing, signing in or starting

Keys are typed, and not shown, or come from the environment (AGENT_API_KEY, TELEGRAM_BOT_TOKEN and the like). They are not taken from
the command line, which other programs can read."""
from __future__ import annotations

import difflib
import getpass
import hashlib
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
VENV = RUNTIME / ".venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
NEEDS = RUNTIME / "requirements"
NOT_SUPPORTED = """Not on the list, and why:
  OpenCode     only a plugin in JavaScript can refuse a tool call there, so this body's guard could not
  Cursor CLI   its hooks were reported to be unreliable on Windows, and its headless mode is still changing
  Aider, Goose, Crush and others: no hook that can refuse a tool call was found, or none was looked for yet
  docs/ENGINES.md says what a program must be able to do, and how to add one."""


class Stop(Exception):
    """Told to the person, and the end."""


# ------------------------------------------------------------------ asking
NAMES = {"understood", "voice", "recall", "engine", "install", "signin", "provider", "url", "day", "newkey", "mind", "spare", "clerk",
         "home", "agent", "operator", "channels", "programs", "webhook", "chat", "spoken", "backup", "check", "autostart", "start"}


def unknown(given: dict[str, str]) -> str:
    """What is wrong with the answers that were given beforehand, before anything is done. A channel's own are looked at once it can be asked."""
    from body import engines
    there = {f.stem for f in (RUNTIME / "body" / "channels").glob("[a-z]*.py")} - {"base"}              # the channels; to import them takes packages
    for name in given:
        if name.isupper() and re.search(r"TOKEN|PASSWORD|PASSPHRASE|SECRET|_KEY", name):
            return f"{name} is not taken from the command line, where others can read it: set it in the environment"
        if name not in NAMES | there and not name.isupper():
            near = difflib.get_close_matches(name.lower(), NAMES | there, 1)
            return f"there is no question called {name}{f'; is it {near[0]}?' if near else ''}. There are: {', '.join(sorted(NAMES))}"
    if (e := given.get("engine")) and e.strip().lower().replace("-", "_") not in engines.NAMES:
        return f"there is no engine called {e}; there are {', '.join(engines.NAMES)}. A model of Ollama, LM Studio or llama.cpp is engine=direct"
    return ""


def unknown_settings(given: dict[str, str]) -> str:
    """The same for the settings in capitals: those of the channels that are chosen, and no others."""
    from body import channels
    names = [n for n in re.split(r"[\s,]+", given.get("channels", "").lower()) if n in channels.NAMES] or channels.chosen() or \
        ["telegram" if os.environ.get("TELEGRAM_BOT_TOKEN") else "page"]
    has = {k for kind in map(channels.find, names) for k in (*kind.optional, *kind.asks, *(kind.settings if kind.label != "Telegram" else ()))}        # its one is the question "chat"
    if wrong := [n for n in given if n.isupper() and n not in has]:
        return (f"{wrong[0]} is not a setting of {', '.join(names)}" + (f"; there are {', '.join(sorted(has))}" if has else "")
                + ". Everything else is changed in .env, or on the page")
    return ""


class Asker:
    """`seldom`, in any of these: few want another answer than the usual one. It is taken, and told at the end, unless --all was said."""

    def __init__(self, given: dict[str, str] | None = None, auto: bool = False, everything: bool = True):
        self.given, self.auto, self.everything = dict(given or {}), auto, everything
        self.taken: list[str] = []
        self.passphrase = ""              # the page's, when this setup has made it: shown once more at the end, and kept nowhere
        self.copies = ""                  # the locked copies', the same way

    def _passes(self, seldom: str, answer: str) -> bool:
        if seldom and not self.auto and not self.everything:
            self.taken.append(f"{seldom}: {answer}")
            return True
        return False

    def _line(self, prompt: str) -> str:
        try:
            return input(prompt).strip()
        except EOFError:
            raise Stop("there is nobody to answer; use --auto and --set NAME=VALUE") from None

    def text(self, name: str, question: str, default: str = "", seldom: str = "") -> str:
        if name in self.given:
            return self.given[name]
        if self.auto or self._passes(seldom, default or "none"):
            return default
        return self._line(f"{question} [{name}]{f' ({default})' if default else ''}: ") or default

    def yes(self, name: str, question: str, default: bool = False, acts: bool = False, seldom: str = "") -> bool:
        """`acts`: a yes installs, signs in or starts something, or allows it. --auto never gives that one."""
        if name in self.given:
            return self.given[name].lower() in ("1", "y", "yes", "true", "on")
        if self.auto:
            return default and not acts
        if self._passes(seldom, "yes" if default else "no"):
            return default
        said = self._line(f"{question} [{name}] ({'Y/n' if default else 'y/N'}): ").lower()
        return said in ("y", "yes") if said else default

    def pick(self, name: str, question: str, rows: list[tuple[str, str]], default: str = "", others: bool = False, seldom: str = "") -> str:
        """One of the rows (what it is called, what to say about it): by number, by name, or by a part of it that narrows the list.
        `others`: a name that is not among them may be meant all the same."""
        names = [r[0] for r in rows]
        if name in self.given or self.auto or default and self._passes(seldom, default):
            return self.given.get(name, default)
        shown = rows
        while True:
            for n, (value, about) in enumerate(shown[:25], 1):
                print(f"  {n:>2}  {value}{'  ' + about if about and about != value else ''}{'   <- now' if value == default else ''}")
            if len(shown) > 25:
                print(f"      … and {len(shown) - 25} more; type a part of the name to see fewer")
            said = self._line(f"{question} [{name}]{f' ({default})' if default else ''}: ") or default
            if said.isdigit() and 1 <= int(said) <= min(len(shown), 25):
                return shown[int(said) - 1][0]
            if said in names:
                return said
            found = [r for r in rows if said and said.lower() in f"{r[0]} {r[1]}".lower()]
            if said and not found and others and self.yes(name, f"  {said!r} is not on the list. Use it all the same?"):
                return said
            shown = found or rows
            print(f"  {len(found)} with {said!r}:" if found else "  that is not one of them")

    def secret(self, name: str, question: str) -> str:
        if self.auto or os.environ.get(name) and name not in _from_file():
            return os.environ.get(name, "")
        try:
            return getpass.getpass(f"{question} (what you type is not shown): ").strip()
        except EOFError:
            raise Stop(f"there is nobody to type it; set {name} in the environment") from None


def _from_file() -> set[str]:
    return set(filter(None, os.environ.get("AGENT_FROM_ENV_FILE", "").split(",")))


def again() -> str:
    """How this is started."""
    return "setup.cmd" if os.name == "nt" else "sh setup.sh"


def head(text: str) -> None:
    print(f"\n--- {text} " + "-" * max(70 - len(text), 3))


# ------------------------------------------------------------------ before there is a virtual environment
def _pip(*args: str) -> None:
    if subprocess.call([str(PY), "-m", "pip", "--disable-pip-version-check", *args], cwd=str(RUNTIME), env=_without_keys()):
        raise Stop("pip could not install that; what it says above is why. Run the setup again when it is put right")


def packages(ask: Asker) -> None:
    """The runtime's own Python, with what it needs. Every package is pinned to a version and to its hash."""
    if sys.version_info < (3, 12):
        raise Stop(f"this is Python {sys.version.split()[0]}; 3.12 or newer is needed")
    if not shutil.which("git"):
        raise Stop("git is not here, and the agent's memory is kept with it. " + (
            "winget install --id Git.Git -e" if os.name == "nt" else "xcode-select --install" if sys.platform == "darwin" else
            "Install it with your system's package manager, such as: sudo apt install git"))
    if not PY.is_file():
        head("Python packages")
        print(f"They go into {VENV}, and nothing outside it is touched.")
        there = VENV.exists()
        if subprocess.call([sys.executable, "-m", "venv", str(VENV)]):
            if not there:
                shutil.rmtree(VENV, ignore_errors=True)         # half of one would be taken for a whole one the next time
            raise Stop("no virtual environment could be made. On Debian and Ubuntu: sudo apt install python3-venv. Then run this again")
    done = VENV / "installed.txt"
    had = set(done.read_text().split()) if done.is_file() else set()
    want = {"base"}
    if ask.yes("voice", "Replies spoken as well as written, and voice notes understood? About 400 MB more", _part_of(had, "voice"), seldom="replies spoken, and voice notes understood"):
        want.add("voice")
    if ask.yes("recall", "Memory searched by meaning as well as by words? 1 to 5 GB more, and slow without a graphics card", _part_of(had, "recall"),
               seldom="memory searched by meaning as well as by words"):
        want.add("recall")
    if ask.taken:
        print(f"Not asked about: {'; '.join(ask.taken)}. {again()} --all does, now or later.")
    for part in sorted(want):
        file = NEEDS / f"{part}.txt"
        mark = f"{part}:{hashlib.sha256(file.read_bytes()).hexdigest()[:16]}"
        if mark not in had:
            print(f"installing requirements/{part}.txt …")
            _pip("install", "-q", "--require-hashes", "-r", str(file))
            had = {h for h in had if not h.startswith(part + ":")} | {mark}
            done.write_text("\n".join(sorted(had)) + "\n")
    if "recall" in want and "models:1" not in had:
        if subprocess.call([str(PY), "-c", "from memory_mcp import embed; embed.fetch()"], cwd=str(RUNTIME), env={**_without_keys(), "HF_HUB_OFFLINE": "0"}):
            print("HINT  The models could not be fetched. Until the setup is run again, memory is searched by its words alone.")
        else:
            done.write_text("\n".join(sorted(had | {"models:1"})) + "\n")
    if "recall" in want and os.name == "nt" and shutil.which("nvidia-smi"):
        print("HINT  To search on your NVIDIA card, put its build of PyTorch in by hand (README, \"Searching memory by meaning\").")


def _part_of(had: set[str], part: str) -> bool:
    return any(h.startswith(part + ":") for h in had)


# ------------------------------------------------------------------ the .env
def save(new: dict[str, str]) -> None:
    from body import settings
    try:
        settings.save(new)
    except settings.Unfit as e:
        raise Stop(str(e)) from None


# ------------------------------------------------------------------ the mind
def how_it_stands(name: str) -> tuple[str, str]:
    """(what to say about an engine, "ready" | "signin" | "missing" | "direct")"""
    from body import engines
    e = engines.find(name)
    tried = "" if e.can.checked else "; never run against the real program yet"
    if not e.program:
        return f"no other program: a model's API with your key, or a model on this computer{tried}", "direct"
    start = e.here()
    if not start:
        return f"{e.cli}: not installed. Needs {e.account}{tried}", "missing"
    return f"{e.cli}: installed" + {True: " and signed in", False: ", not signed in", None: ""}[(s := e.signed_in(start))] + tried, "ready" if s is not False else "signin"


def ways_to_install(e) -> list[tuple[str, list[str]]]:
    """(what is run, the command) for this system, the best first. ["script", address] stands for the maker's own script."""
    from body.machine import WINDOWS, which
    out = []
    if WINDOWS:
        if e.winget and which("winget"):
            out.append((f"winget install --id {e.winget} -e", ["winget", "install", "--id", e.winget, "-e", "--source", "winget"]))
    else:
        if e.script:
            out.append((f"the maker's script, {e.script}", ["script", e.script]))
        if e.brew and which("brew"):
            out.append((f"brew install {e.brew}", ["brew", "install", *e.brew.split()]))
    if e.npm and which("npm"):
        out.append((f"npm install -g {e.npm}", ["npm", "install", "-g", e.npm]))
    return out


def _without_keys() -> dict[str, str]:
    from body.secrets import keyless
    return keyless()


def run_installer(command: list[str]) -> int:
    from body.machine import which
    if command[0] != "script":
        return subprocess.call([which(command[0]) or command[0], *command[1:]], env=_without_keys())
    import httpx
    r = httpx.get(command[1], follow_redirects=True, timeout=60)
    r.raise_for_status()
    if r.url.scheme != "https" or not r.text.lstrip().startswith("#!"):
        raise Stop(f"what came from {command[1]} is not a script; nothing was run")
    with tempfile.TemporaryDirectory(prefix="agent-setup-") as d:       # whole before it is started, unlike curl | sh
        f = Path(d) / "install.sh"
        f.write_bytes(r.content)
        return subprocess.call(["bash" if "bash" in r.text.splitlines()[0] and which("bash") else "sh", str(f)], env=_without_keys())


def a_program(ask: Asker, name: str) -> None:
    """The CLI there, and someone signed in to it."""
    from body import engines
    e = engines.find(name)
    if not e.here():
        ways = ways_to_install(e)
        if not ways:
            raise Stop(f"{e.cli} is not here, and no way to install it from here was found. See {e.page}, then run this again")
        said, command = ways[0]
        print(f"{e.cli} is not here. The maker's own way for this computer: {said}")
        if not ask.yes("install", "Run that now?", acts=True):
            raise Stop(f"without {e.cli} there is no mind. Install it ({e.page}), then run this again")
        code = run_installer(command)
        if not e.here():
            raise Stop(f"that ended with code {code}, and {e.cli} is still not found. In a new terminal it may be; run this again there")
    start = e.here()
    print(f"{e.cli} {e.version('')}: {' '.join(start)}")
    if (now := e.signed_in(start)) is True:
        return
    words = e.SIGN_IN.split()
    if len(words) > 1 and all(re.fullmatch(r"[\w-]+", w) for w in words):
        print(f"{'Nobody is signed in.' if now is False else 'Whether somebody is signed in can not be asked.'} It needs {e.account}.")
        if ask.yes("signin", f"Start its own sign-in now ({e.SIGN_IN})?", now is False, acts=True):
            subprocess.call([*start, *words[1:]], env=_without_keys())
            if e.signed_in(start) is False:
                raise Stop(f"nobody is signed in yet. Try {e.SIGN_IN} in a terminal, then run this again")
    else:
        print(f"To sign in: {e.SIGN_IN}")


def an_api(ask: Asker) -> dict[str, str]:
    """A company's API or a server on this machine, and the key for it."""
    from body import paths
    from body.direct import providers
    with ThreadPoolExecutor() as at_once:
        here = [p for p in providers.ALL.values() if p.local]
        up = {p.name for p, there in zip(here, at_once.map(providers.answering, here)) if there}
    rows = [(p.name, p.title + (" (running now)" if p.name in up else "") + (f": {p.note}" if p.note else "")) for p in providers.ALL.values()]
    name = ask.pick("provider", "Whose model?", rows, paths.get("AGENT_API_PROVIDER") or next(iter(sorted(up)), "") or "anthropic")
    if name not in providers.ALL:
        raise Stop(f"{name!r} is not one of {', '.join(providers.ALL)}")
    p = providers.ALL[name]
    was = paths.get("AGENT_API_URL") if paths.get("AGENT_API_PROVIDER") == name else ""
    new = {"AGENT_API_PROVIDER": name, "AGENT_API_URL": ask.text("url", "The server's address, with its /v1", was) if name == "custom" else was}
    address = new["AGENT_API_URL"] or p.url
    if not re.match(r"https?://", address):
        raise Stop("the address has to begin with https:// or http://")
    if address.startswith("http://") and not re.match(r"http://(localhost|127\.|\[::1\])", address):
        print("NOTE  That address is not encrypted: the key and everything the agent says and reads can be seen on the way there.")
    os.environ.update(new)
    if not p.local:
        new |= a_key(ask, p)
        print("This is paid for by use, and an agent that lives all day uses a great deal: each step sends the whole conversation again.\n"
              "Set a spending limit at the provider before you go on.")
        if paths.get("AUTOCOMPACT", "300000") == "300000":
            new["AUTOCOMPACT"] = "150000"
            print("So that it costs less, the conversation is shortened at 150,000 tokens (AUTOCOMPACT in .env).")
        from body import orders
        most = ask.text("day", "Tokens a day after which it starts nothing more by itself (2M: two million; 0: no limit). Your messages are answered all "
                               "the same. Times the price of a million, this is about what it costs by itself on a day", paths.get("AGENT_DAY_TOKENS") or "2M")
        if orders.tokens(most) < 0:
            raise Stop(f"{most!r} is not a number of tokens")
        new["AGENT_DAY_TOKENS"] = most
    return new


def a_key(ask: Asker, p) -> dict[str, str]:
    import httpx
    from body import paths
    from body.direct import providers
    if (have := providers.key(p)) and not ask.yes("newkey", f"There is a key for {p.title}. Put in another?"):
        os.environ["AGENT_API_KEY"] = have
        return {"AGENT_API_KEY": have} if paths.from_file().get("AGENT_API_KEY") != have else {}
    if p.key_page:
        print(f"You make a key at {p.key_page}")
    key = ask.secret("AGENT_API_KEY", "The key") or (os.environ.get(p.key_env, "") if p.key_env else "")
    if not key and p.name != "custom":
        raise Stop(f"{p.title} needs a key")
    try:
        providers.minds(p, providers.url(p), key, paths.get("AGENT_API_WIRE"))
        print("The key works.")
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403):
            raise Stop(f"{p.title} refuses that key ({e.response.status_code})") from None
        print(f"NOTE  {p.title} answered {e.response.status_code}; the key could not be tried")
    except (httpx.HTTPError, ValueError) as e:
        print(f"NOTE  {p.title} can't be reached now ({type(e).__name__}); the key could not be tried")
    os.environ["AGENT_API_KEY"] = key
    return {"AGENT_API_KEY": key}


def the_minds(ask: Asker, name: str) -> dict[str, str]:
    from body import engines, paths
    e = engines.find(name)
    same = paths.from_file().get("AGENT_ENGINE") == name
    offers = e.offers(e.here() if e.program else [])

    def one(key: str, var: str, question: str, usual: str, none: str = "", seldom: str = "") -> str:
        now = (paths.get(var) if same else "") or usual
        rows = offers + ([("none", none)] if none else [])
        if now and now not in [r[0] for r in rows]:
            rows.append((now, ""))
        said = (ask.pick(key, question, rows, now or ("none" if none else ""), others=True, seldom=seldom) if offers else
                ask.text(key, question + " (its exact name)", now, seldom=seldom))
        return "" if said == "none" else said
    mind = one("mind", "AGENT_SELF_MODEL", "The agent's mind", e.default_mind)
    if not mind and name == "direct":
        raise Stop("the standalone engine has to be told which model (AGENT_SELF_MODEL)")
    spare = one("spare", "AGENT_FALLBACK_MODEL", "Its spare, when the first is at its limit", e.spare_mind, "no spare", seldom="the spare mind")
    clerk = one("clerk", "AGENT_HOUSEKEEPING_MODEL", "For summaries and other clerical work (a cheap one will do)", mind, seldom="the mind for clerical work")
    if name == "direct":
        _look_at(mind)
    return {"AGENT_SELF_MODEL": mind, "AGENT_FALLBACK_MODEL": spare, "AGENT_HOUSEKEEPING_MODEL": clerk}


def _look_at(mind: str) -> None:
    from body import paths
    from body.direct import providers
    p = providers.active()
    if p.local:
        print(f"Asking {p.title} how much {mind} can hold; a large model takes a while to load …")
    holds = providers.window(p, providers.url(p), providers.key(p), mind)
    if holds and holds < 64_000 and not paths.get("AGENT_CONTEXT_TOKENS"):
        print(f"NOTE  It holds {holds:,} tokens as it is set up now, and an agent needs 64,000 or more. {p.note}")
        if p.name == "ollama":
            print("      Stop Ollama and start it with: OLLAMA_CONTEXT_LENGTH=64000 ollama serve")
    elif holds:
        print(f"It holds {holds:,} tokens.")


# ------------------------------------------------------------------ the home
def the_home(ask: Asker) -> dict[str, str]:
    from body import machine, paths
    from body import sync
    from body.secrets import GateFailed, refuse_staged
    home = Path(os.path.expanduser(ask.text("home", "The agent's own folder", str(paths.home())))).absolute()
    if home == RUNTIME or home.is_relative_to(RUNTIME) or RUNTIME.is_relative_to(home):
        raise Stop("the agent's folder and the runtime have to be apart: the agent may write in the one and not in the other")
    if home == Path.home():
        raise Stop("that is your own folder; give the agent one of its own")
    new = {"AGENT_HOME": str(home)}
    fresh = not home.exists()
    home.mkdir(parents=True, exist_ok=True)
    if fresh:
        machine.only_mine(home)
    boot = next((home / n for n in ("AGENTS.md", "CLAUDE.md") if (home / n).is_file()), None)
    if boot:
        print(f"{boot} is there and stays as it is.")
    else:
        agent = " ".join(ask.text("agent", "What is the agent called?", "Agent").split()) or "Agent"
        person = " ".join(ask.text("operator", "And what should it call you?", "Operator").split()) or "Operator"
        text = (RUNTIME / "config" / "home" / "AGENTS.md").read_text(encoding="utf-8")
        (home / "AGENTS.md").write_text(text.replace("{AGENT}", agent).replace("{OPERATOR}", person), encoding="utf-8", newline="\n")
        for d in ("memory", "identity", "work"):
            (home / d).mkdir(exist_ok=True)
        new |= {"AGENT_DAY_ZERO": date.today().isoformat(), "AGENT_SERVICE": re.sub(r"[^A-Za-z0-9 _-]", "", agent).strip() or "Agent"}
        print(f"Its first page is {home / 'AGENTS.md'}. Read it, and make it yours: the agent can't change it, and it starts every day with it.")
    if not (home / ".git").exists():
        ignore = home / ".gitignore"
        if not ignore.exists():
            shutil.copyfile(RUNTIME / "config" / "home" / "gitignore", ignore)
        sync._git(home, "init", "-q", "-b", "main")
        sync.add_all(home)
        try:                                     # the folder may have been in use for years: what is in it is looked through as before any commit
            _, gate = refuse_staged(home)
            big = sync.skip_oversized(home)
            sync._git(home, *sync.AUTHOR, "commit", "-q", "-m", "The first day")
            for note in filter(None, (gate, big)):
                print(f"NOTE  {note}")
        except GateFailed as e:
            print(f"NOTE  nothing is committed yet: {e}")
        print("It is a git repository, so what the agent changes or deletes in it can be had back, for as long as this disk lives. To have it\n"
              "elsewhere as well, make a PRIVATE one and add it as origin; the body pushes after every breath, and not to one that anyone can read.")
    return new


# ------------------------------------------------------------------ the second copy
def the_copies(ask: Asker) -> None:
    """Saved before the first is made, and that one is made at once: a folder that can't be written to shows here, and not in the night."""
    from body import backup, paths
    had = paths.ruled("AGENT_BACKUP_TO")
    print("All that the agent is lies on this computer's disk, and nowhere else. Name a folder, and each night a locked copy of everything goes into it.\n"
          "Best is one on another disk, or one that a service of yours keeps elsewhere too (OneDrive, Dropbox, a network drive).")
    said = ask.text("backup", "Which folder? Or none", had or "none").strip().strip("\"'")
    if said.lower() in ("", "none", "no"):
        if had:
            save({"AGENT_BACKUP_TO": ""})
        print("Then there is only this one. If the disk breaks, the agent is gone.")
        return
    to = Path(os.path.expanduser(said)).absolute()
    if any(to == p or to.is_relative_to(p) for p in (paths.home().absolute(), paths.state().absolute(), RUNTIME)):
        raise Stop("the folder for the copies has to be apart from the agent's own and from the runtime: what breaks those would break the copies")
    phrase = os.environ.get("AGENT_BACKUP_PASSPHRASE") or paths.get("AGENT_BACKUP_PASSPHRASE")
    if not phrase:
        phrase = "" if ask.auto else ask.secret("AGENT_BACKUP_PASSPHRASE", "A passphrase to lock them with, of 12 characters or more, or press Enter and take one that is made up for you")
        if not phrase:
            phrase = ask.copies = _made_up()
            print(f"\n    The copies' passphrase:  {phrase}\n\nWrite it down somewhere that is not this computer. Without it nobody can open them, and this computer is what may be gone.")
    if len(phrase) < backup.SHORTEST:
        raise Stop(f"the copies' passphrase is shorter than {backup.SHORTEST} characters")
    save({"AGENT_BACKUP_TO": str(to), "AGENT_BACKUP_PASSPHRASE": phrase})
    try:
        if not to.is_dir() or not any(backup.NAME.fullmatch(f.name) for f in to.iterdir()):
            print(f"The first: {backup.write(to, phrase)[1]}.")
    except (backup.Trouble, OSError) as e:
        raise Stop(f"no copy could be made in {to}: {e}") from None
    if to.stat().st_dev == paths.home().stat().st_dev:
        print("NOTE  That folder is on the same disk as the agent. It helps if something is deleted, and not if the disk breaks, unless a service copies it elsewhere.")


def _made_up() -> str:
    return "-".join("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(5)) for _ in range(4))


# ------------------------------------------------------------------ where the two of them talk
def the_channels(ask: Asker, wait_s: int = 300) -> None:
    from body import channels, paths
    now = channels.chosen()
    print("They are one conversation: whatever you write, anywhere, the same agent hears, and it answers where you wrote last.\n"
          "With two, one can take over when the other is down.\n")
    for name in channels.NAMES:
        print(f"  {name:<9} {channels.label(name)}{'  <- now' if name in now else ''}" + {
            "page": ": in the browser, on this computer only. It needs no account, and shows the agent's plan, memory, skills, proposals and settings as well",
            "email": ": slow, and a yes in a mail can't let a change into the runtime"}.get(name, ""))
    usual = ",".join(now) or ("telegram" if os.environ.get("TELEGRAM_BOT_TOKEN") else "page")
    print("\nThe page is enough to begin with. To write from your phone as well, add one that is an app there: page,telegram. That can be done later too.")
    said = ask.text("channels", "Which, separated by commas, the usual one first? Or none: then it can act, and neither hear nor speak", usual)
    names = list(dict.fromkeys(n for n in re.split(r"[\s,]+", said.lower()) if n and n != "none"))
    if wrong := [n for n in names if n not in channels.NAMES]:
        raise Stop(f"there is no channel called {', '.join(wrong)}; there are {', '.join(channels.NAMES)}")
    done: list[str] = []
    for name in names:
        kind = channels.find(name)
        head(kind.label)
        new = {}
        if kind.missing(channels.settings(name)) or any(k in ask.given for k in kind.settings) or ask.yes(name, f"{kind.label} is set up. Change it?"):
            new = {"telegram": telegram, "page": the_page}.get(name, lambda ask, wait_s: a_channel(ask, name, wait_s))(ask, wait_s)
        new |= {k: ask.given[k] for k in kind.optional if k in ask.given}
        done.append(name)
        save(new | {"AGENT_CHANNELS": ",".join(done)})           # each at once: the next may come to nothing
    if not names:
        save({"AGENT_CHANNELS": "none"})


def a_channel(ask: Asker, name: str, wait_s: int = 300) -> dict[str, str]:
    """Its keys, its settings, and the proof that whoever answers there is the one who sits here."""
    from body import channels, paths
    kind, new = channels.find(name), {}
    have = channels.settings(name)
    print(kind.how + "\n")
    for k in kind.keys:
        new[k] = ask.secret(k, {"EMAIL_PASSWORD": "Its password"}.get(k, "The token"))
        if not new[k]:
            raise Stop(f"{kind.label} doesn't work without it ({k})")
        os.environ[k] = new[k]                                    # so that no message below can show it
    for k, question in kind.asks.items():
        usual = have.get(k) or (m[1] if (m := re.search(r"\((http://127[^)]+)\)", question)) else "")
        new[k] = ask.text(k, question, usual).strip()
        if not new[k]:
            raise Stop(f"{kind.label} doesn't work without it ({k})")
    new |= {k: ask.given[k] for k in (*kind.settings, *kind.optional) if k not in kind.asks and k in ask.given}
    there = kind({**have, **new}, paths.state(), Path(tempfile.gettempdir()))
    try:
        print(f"Connected as {there.check()}.")
        if not ask.auto:
            new |= _meet(there, wait_s)
    except Stop:
        raise
    except Exception as e:  # noqa: BLE001 — whatever the service or the network says, it is the answer
        from body.secrets import redacted
        raise Stop(redacted(f"{kind.label}: {e}" if str(e) else f"{kind.label}: {type(e).__name__}")) from None
    if lacks := kind.missing({**have, **new}):
        raise Stop(f"--auto needs --set {lacks[0]}=…")
    return new


def _meet(there, wait_s: int) -> dict[str, str]:
    """A name can be mistyped, and then a stranger would be listened to. So whoever answers has to know what only this screen shows."""
    from body import paths
    from body.state import State
    code, mark, until = f"{secrets.randbelow(900_000) + 100_000}", None, time.monotonic() + wait_s
    there.listen(None)                                            # mail that is there already is not an answer
    ok, why = there.send("This is the body of your agent. Please answer this with the number that the setup shows you on its screen.")
    if not ok:
        raise Stop(f"{there.label} did not take a message to you: {why}")
    print(f"\nIt has just written to you on {there.label}. Answer it there with this number:   {code}\n(waiting, up to {wait_s // 60} minutes)")
    learned = None
    while time.monotonic() < until:
        for mark, raw in there.listen(mark):
            heard = there.read(raw) if raw is not None else None
            if heard and code in heard.text:
                learned = there.learn(raw)
        if learned is not None:
            paths.state().mkdir(parents=True, exist_ok=True)
            with State(paths.state()) as db:
                db.set(f"heard {there.name}", mark or "")         # the agent need not find the number in its inbox
            there.send("It hears you. Nobody else is listened to here.")
            print("Heard you.")
            return learned
    raise Stop("the number did not come")


def the_page(ask: Asker, wait_s: int = 0) -> dict[str, str]:
    from body import paths
    from body.channels.page import PORT, sealed
    print("It answers on this computer only, to whoever knows its passphrase. The agent's own programs run here too, so the passphrase is what\n"
          "keeps them from speaking as you: don't give it to the agent, and don't keep it in a file here.")
    made = _made_up()
    own = "" if ask.auto else ask.secret("PAGE_PASSPHRASE", "Type one of 12 characters or more, or press Enter and take one that is made up for you")
    if own and len(own) < 12:
        raise Stop("that is shorter than 12 characters")
    new = {"AGENT_PAGE_SECRET": sealed(own or made)}
    if not own:
        ask.passphrase = made
        print(f"\n    Your passphrase:  {made}\n\nIt is not kept anywhere, so write it down. Lost it? Run this again.")
    if not paths.get("AGENT_PAGE_KEY") and ask.yes("programs", "Will programs write to the agent or call it (a bridge to another messenger, a script, your home's automation)?",
                                                       seldom="a key for programs that write to the agent"):
        new["AGENT_PAGE_KEY"] = secrets.token_urlsafe(32)
        print("Their key is AGENT_PAGE_KEY, in the file with the keys. docs/CHANNELS.md shows its use. No yes that comes with it approves anything.")
    print(f"Once the body runs: http://127.0.0.1:{ask.given.get('AGENT_PAGE_PORT') or paths.ruled('AGENT_PAGE_PORT') or PORT} or {_shown(PY)} scripts/talk.py")
    return new


def telegram(ask: Asker, wait_s: int = 300) -> dict[str, str]:
    from body.channels.telegram import Telegram
    print("In Telegram, write /newbot to @BotFather and follow it. It ends by giving you the bot's token.\n"
          "Whoever has the token can read what you write to the bot, so give it to nobody.")
    token = ask.secret("TELEGRAM_BOT_TOKEN", "The token")
    if not re.fullmatch(r"\d{6,}:[\w-]{30,}", token):
        raise Stop("that doesn't look like a bot's token (numbers, a colon, then 35 letters and numbers)")
    os.environ["TELEGRAM_BOT_TOKEN"] = token                          # so that no message below can show it
    tg = Telegram({"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": ""}, Path(tempfile.gettempdir()))
    me = _bot(tg, "getMe")
    if hook := _bot(tg, "getWebhookInfo").get("url"):
        print(f"NOTE  Another program receives this bot's messages, at {hook}. If that isn't yours, somebody else has the token:\n"
              "      write /revoke to @BotFather and start again with the new one.")
        if not ask.yes("webhook", "It is mine; take the bot over from it?", acts=True):
            raise Stop("a bot can serve only one program")
        _bot(tg, "deleteWebhook")
    if chat := ask.given.get("chat"):
        if not chat.isdigit():
            raise Stop("TELEGRAM_CHAT_ID has to be your own number: in a group, others could speak with your voice")
        return {"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": chat}
    if ask.auto:
        raise Stop("--auto needs --set chat=<your own Telegram number>")
    code = f"{secrets.randbelow(900_000) + 100_000}"          # anyone can write to a bot; only you see this
    print(f"\nNow open https://t.me/{me.get('username')} , press Start, and send it this number:   {code}\n(waiting, up to {wait_s // 60} minutes)")
    offset, until = None, time.monotonic() + wait_s
    while time.monotonic() < until:
        for u in _bot(tg, "getUpdates", timeout=20, allowed_updates=["message"], **({"offset": offset} if offset else {})):
            offset, m = u["update_id"] + 1, u.get("message") or {}
            if code not in (m.get("text") or ""):
                continue
            if (m.get("chat") or {}).get("type") != "private":
                print("That came from a group. Write to the bot itself: in a group, others could speak with your voice.")
                continue
            _bot(tg, "getUpdates", offset=offset, timeout=0)            # taken in: the agent must not find it in its inbox
            tg.have["TELEGRAM_CHAT_ID"] = str(m["chat"]["id"])
            tg.send("This is the body of your agent. It hears you.")
            print(f"Heard {(m.get('from') or {}).get('first_name') or 'you'}. Nobody else will be listened to.")
            return {"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": tg.chat_id}
    raise Stop("the number did not come")


def _bot(tg, method: str, **params):
    import httpx
    from body.channels.base import Refused, Trouble
    from body.secrets import redacted
    try:
        return tg._call(method, **params)
    except (Refused, Trouble, httpx.HTTPError, ValueError) as e:
        more = " Another program reads this bot's messages." if "409" in str(e) else ""
        raise Stop(redacted(f"Telegram: {e}.{more}")) from None


# ------------------------------------------------------------------ the whole of it
def steps(ask: Asker) -> int:
    from body import engines, paths, service
    paths.load_env()
    if wrong := unknown_settings(ask.given):
        raise Stop(wrong)
    print("""
This sets up a program that keeps an AI agent running on this computer, day and night.

  - The agent works with its questions switched off, because nobody is there to answer them. Whatever your user can
    do here, it can do: read your files, run programs, use the web, spend what its account allows.
  - A guard stops a list of ways to destroy your files, its own memory or its body. It is a seatbelt, not a wall.
  - What it reads can try to mislead it. Give it no more than you would give a stranger with good references.

The safest place for it is a computer, a virtual machine or at least a user account of its own. SECURITY.md says more.""")
    if not ask.yes("understood", "Go on?", acts=True):
        raise Stop("nothing was changed")

    head("The mind")
    told = ask.given.get("engine")             # then none of the programs is looked for, which takes seconds
    rows = [] if told else [(n, how_it_stands(n)[0]) for n in engines.NAMES if n != "stub"] + [("stub", "no mind at all: it answers by rule, to see the body move")]
    engine = ask.pick("engine", "What runs the agent's mind?", rows + [("why", "which programs are not here, and why")], told or _likely())
    while engine == "why":
        print(NOT_SUPPORTED)
        engine = ask.pick("engine", "What runs the agent's mind?", rows, _likely())
    e = engines.find(engine)
    new = {"AGENT_ENGINE": e.name}
    os.environ["AGENT_ENGINE"] = e.name
    if e.name == "direct":
        new |= an_api(ask)
    elif e.name != "stub":
        a_program(ask, e.name)
    if e.name != "stub":
        new |= the_minds(ask, e.name)
    save(new)

    head("Its home")
    save(the_home(ask))

    head("Where you two talk")
    the_channels(ask)
    aloud = _has("edge_tts") and ask.yes("spoken", "Every reply spoken as well as written? The text goes to Microsoft's speech service for it",
                                         paths.get("VOICE_ON_EVERY_MESSAGE", "0") == "1", seldom="every reply spoken as well")
    save({"VOICE_ON_EVERY_MESSAGE": "1" if aloud else "0"})

    head("If this computer breaks")
    the_copies(ask)

    head("What the engine reads")
    code = subprocess.call([sys.executable, str(RUNTIME / "scripts" / "configure.py")])
    if code:
        raise Stop("see TO DO above; run this again when it is done")

    if e.name != "stub":
        head("A try")
        print("scripts/check_engine.py asks the real mind about eight short questions in a throwaway folder: whether it wakes, remembers, has its\n"
              "tools, and above all whether the guard can stop it. It costs a few cents, or a little of your plan.")
        if not e.can.checked:
            print(f"NOBODY has run this engine against the real {e.cli} yet. Don't start the agent before this has passed.")
        if ask.yes("check", "Run it now?", True, acts=True):
            mind = new.get("AGENT_SELF_MODEL") or paths.get("AGENT_SELF_MODEL")
            if subprocess.call([sys.executable, str(RUNTIME / "scripts" / "check_engine.py"), e.name, *(["--mind", mind] if mind else [])]):
                raise Stop("it did not pass. Don't start the agent on this engine; what failed stands above")

    head("Starting")
    start = [sys.executable, str(RUNTIME / "scripts" / "start.py")]
    always = ask.yes("autostart", "Start it now, and by itself whenever you sign in?", acts=True)
    now = not always and ask.yes("start", "Only now, then, in this window, until you close it?", acts=True)
    if always:
        subprocess.call([sys.executable, str(RUNTIME / "scripts" / "autostart.py"), "on"])
    print("\nDone. " + ("It is starting." if always or now else f"To start it: {' '.join(map(_shown, map(Path, start)))}\n"
                        f"      or, by itself whenever you sign in: {_shown(PY)} scripts/autostart.py on   ({service.name(service.BODY)})"))
    for line in what_next(ask, always):
        print(f"  {line}")
    if now:
        with ThreadPoolExecutor(1) as beside:
            beside.submit(open_page, ask)
            return subprocess.call(start)
    if always:
        open_page(ask)
    return 0


def _page_at() -> str:
    from body import channels, paths
    from body.channels.page import PORT
    return f"http://127.0.0.1:{paths.ruled('AGENT_PAGE_PORT') or PORT}" if "page" in channels.chosen() else ""


def what_next(ask: Asker, always: bool) -> list[str]:
    from body import channels, paths
    rows = []
    if at := _page_at():
        rows += [f"Talk with it      {at}" + (f"   with the passphrase {ask.passphrase}" if ask.passphrase else "")]
    rows += [f"                  on {channels.label(n)}" if rows else f"Talk with it      on {channels.label(n)}" for n in channels.chosen() if n != "page"]
    if paths.get("AGENT_ENGINE") == "stub":
        rows += [f"                  It has no mind yet and answers by rule. To give it one: {again()}"]
    elif channels.chosen():
        rows += ["                  On its first day it writes to you first. Give it a minute or two."]
    if not set(channels.chosen()) - {"page"}:
        rows += [f"On your phone     {again()} --set channels={','.join([*channels.chosen(), 'telegram'])}"]
    if to := paths.ruled("AGENT_BACKUP_TO"):
        rows += [f"A locked copy     each night in {to}" + (f"   with the passphrase {ask.copies}   (write it down elsewhere)" if ask.copies else "")]
    else:
        rows += [f"Only one copy     {again()} --set backup=FOLDER makes a locked one each night, best on another disk"]
    rows += [f"How it is         {_shown(PY)} scripts/status.py" + (f", and scripts/autostart.py off to end it" if always else "")]
    rows += [f"Bring along       {_shown(PY)} scripts/import_memory.py FILE   what ChatGPT, Claude or another agent knows of you"]
    if ask.taken:
        rows += [f"Taken as usual    {'; '.join(ask.taken)}", f"                  {again()} --all asks about these too"]
    return [*rows, f"Change an answer  {again()}"]


def open_page(ask: Asker, wait_s: int = 90) -> bool:
    """Once the body answers there. Where nobody could see a browser, nothing is opened."""
    import webbrowser
    import httpx
    at, until = _page_at(), time.monotonic() + wait_s
    if not at or ask.auto or not (os.name == "nt" or sys.platform == "darwin" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    while time.monotonic() < until:
        try:
            if httpx.get(at, timeout=3).status_code == 200:
                return webbrowser.open(at)
        except httpx.HTTPError:
            time.sleep(1)
    print(f"Nothing answers at {at} yet. {_shown(PY)} scripts/status.py says how the body is.")
    return False


def _shown(p: Path) -> str:
    return f'"{p}"' if " " in str(p) else str(p)


def _likely() -> str:
    """The engine that is set, or the first that is ready, one that has been tried before one that has not."""
    from body import engines, paths
    if set_ := paths.from_file().get("AGENT_ENGINE"):
        return set_
    there = [n for n in engines.NAMES if engines.find(n).program and engines.find(n).here()]
    return next((n for n in there if engines.find(n).can.checked), there[0] if there else engines.DEFAULT)


def _has(module: str) -> bool:
    from importlib.util import find_spec
    return find_spec(module) is not None


def only_the_key(ask: Asker) -> int:
    from body import paths
    from body.direct import providers
    paths.load_env()
    p = providers.active()
    if p is None:
        raise Stop("no provider is set; run the setup without --key")
    ask.given.setdefault("newkey", "yes")
    save(a_key(ask, p))
    print("Saved. A running body takes it at the next breath.")
    return 0


def main(argv: list[str]) -> int:
    given, auto, key, everything, k = {}, False, False, False, 0
    while k < len(argv):
        if argv[k] == "--set" and k + 1 < len(argv) and "=" in argv[k + 1]:
            name, _, value = argv[k + 1].partition("=")
            given[name], k = value, k + 1
        elif argv[k] in ("--auto", "--key", "--all"):
            auto, key, everything = auto or argv[k] == "--auto", key or argv[k] == "--key", everything or argv[k] == "--all"
        else:
            print(__doc__)
            return 0 if argv[k] in ("-h", "--help") else 2
        k += 1
    ask = Asker(given, auto, everything)
    sys.path.insert(0, str(RUNTIME))         # some of the body is asked before there is anything but Python itself: that part needs no packages
    try:
        if wrong := unknown(given):
            raise Stop(wrong)
        if Path(sys.prefix).resolve() != VENV.resolve():         # not yet the runtime's own Python
            packages(ask)
            return subprocess.call([str(PY), str(Path(__file__).resolve()), *argv])
        return only_the_key(ask) if key else steps(ask)
    except Stop as e:
        print(f"\nSTOPPED  {e}")
        return 1
    except KeyboardInterrupt:
        print("\nSTOPPED  as you wished. What was saved so far stays; run this again to go on")
        return 1


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.exit(main(sys.argv[1:]))
