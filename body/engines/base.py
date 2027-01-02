"""What the body asks of whatever runs the mind.

An engine is a coding agent's CLI that can run one turn of a named session without a person at the keyboard. The body
gives it a prompt and gets back a Result, or one of the errors below. The errors matter as much as the answers: what
the body does next (try the other mind, keep the message, open a new session, give up) depends on which one it is.

To add an engine: subclass Engine, fill in the names and the words its CLI uses, write `turn`, `clerk` and `files`,
add it to engines/__init__.py, then run scripts/check_engine.py."""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import shlex
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .. import machine, paths, procs
from ..habits import tool_line  # noqa: F401 (the engines take it from here)
from ..paths import RUNTIME
from ..secrets import KEYS as BODYS_KEYS, keyless

log = logging.getLogger("body.engine")
LAST_WORD_S = 30          # how long a CLI that has closed its output may take to exit
RESET_RE = re.compile(r"resets?\s+(?:at\s+)?([^\n.]+?)(?:\.|$|\n)", re.I)


# ------------------------------------------------------------------ how a turn can fail
class BreathError(Exception):
    """The turn failed on its own account. It is counted, tried again twice, and then given up."""
    began = False          # a mind had written before it broke off, so some of the work may stand


class CapError(BreathError):
    """A usage limit. Nothing is counted: the other mind is tried, and then everything waits for the reset."""

    def __init__(self, text: str):
        super().__init__(text)
        m = RESET_RE.search(text or "")
        self.reset_hint = m.group(1).strip() if m else ""


class OutageError(BreathError):
    """The mind could not be reached: `kind` is network, signin, service or program. Nothing is counted (body/outage.py)."""

    def __init__(self, text: str, kind: str):
        super().__init__(text)
        self.kind = kind


class TimeLimit(BreathError):
    """The time limit in .env, when one is set, stopped it."""


class SessionMissing(BreathError):
    """The session to resume is not there. The body opens a new one and runs the turn in it."""


class SessionInUse(BreathError):
    """A new session was asked for under an id the CLI has already written."""


# ------------------------------------------------------------------ what goes in and what comes out
@dataclass
class Turn:
    prompt: str
    mind: str
    effort: str
    session: str = ""      # the session's id; "" for a new one on an engine that names its own
    new: bool = False      # open it, do not resume it
    timeout: int | None = None
    mail: object = None    # body/midbreath.py: messages to hand over while the turn runs, where the engine can


@dataclass
class Result:
    text: str
    ok: bool
    session_id: str
    model: str
    usage: dict = field(default_factory=dict)            # input_tokens, cache_read_input_tokens, cache_creation_input_tokens, output_tokens
    cost_usd: float = 0.0                                # the session's running total, 0 where the CLI gives none
    turns: int = 0
    raw: dict = field(default_factory=dict)
    models: list[str] = field(default_factory=list)      # every mind that wrote part of it, as the CLI names them
    asked: str = ""                                      # the mind the body asked for
    also_answered: list[int] = field(default_factory=list)   # messages that came mid-reply, answered by this text
    context: int | None = None                           # tokens before the mind at its last step, if the CLI says
    signin_ends: str | None = None                       # when the sign-in runs out (ISO time), if the CLI says


@dataclass(frozen=True)
class Can:
    """What a CLI can do. The body fills in for each one that is False; only `guards` it will not do without."""
    guards: bool = True             # a hook sees each tool call before it runs and can refuse it
    names_sessions: bool = True     # the body may choose a new session's id; else it learns it from the first turn
    hears: bool = True              # takes a message while the turn runs; else it waits for the turn to end
    says_compacted: bool = True     # a hook runs when the context is compacted; else the body infers it from `context`
    hook_speaks: bool = True        # and one after it can put text before the mind; else the next prompt opens with it
    clerk_servers: bool = False     # a clerk can be given a tool server (`servers`), and its calls to it reach the hook
    clerk_files: bool = True        # a clerk reads files with a tool of their own, and not through a shell, which it doesn't get
    clerk_web: str = ""             # what a clerk can do with the web: "search and read", "read pages of", or nothing that is known
    checked: str = ""               # what has been run against the real CLI, and when; "" for nothing yet


class Engine:
    name = ""                       # as in AGENT_ENGINE
    cli = ""                        # what people call the program
    mind = ""                       # what people call who is behind it
    at_work = ""                    # the one that the breath now running was asked of (Session.breathe)
    program = ""                    # the default executable; AGENT_PROGRAM overrides it
    processes: tuple[str, ...] = () # its executables' names, so the guard and the status know a breath when they see one
    can = Can()

    minds: dict[str, str] = {}      # short names for the set_model tool -> the CLI's own
    default_mind = ""               # "" leaves the choice to the CLI
    spare_mind = ""                 # tried when the first is capped; "" for none
    rotate_at_tokens = 0            # close the session, after a handoff, once its context is this large; 0 = never
    rotate_after_compactions = 0    # the same, after this many compactions; 0 = never

    # its words, asked only of the CLI's own error text and never of a transcript: a breath may be reading this file
    CAP = re.compile(r"usage limit|rate limit|quota|too many requests", re.I)
    NETWORK = re.compile(r"connection (error|refused|reset|closed|aborted)|network is unreachable|"
                         r"\b(ENOTFOUND|EAI_AGAIN|ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENETUNREACH|EHOSTUNREACH)\b", re.I)
    SERVICE = re.compile(r"\b50[0234]\b|overloaded|service unavailable|bad gateway|gateway timeout", re.I)
    SIGNIN = re.compile(r"not (logged|signed) in|unauthenticated|failed to authenticate", re.I)
    MISSING = re.compile(r"(session|conversation) .*not found", re.I)
    IN_USE = re.compile(r"session id \S+ is already in use", re.I)

    HOST: tuple[str, int] | None = None       # reached to tell a dead network from a dead service
    switches_off: tuple[str, dict] | None = None     # (a file in the home, what in it would stop the hooks): check_engine.py tries it
    CREDENTIALS: Path | None = None           # a file that changes when someone signs in
    SIGN_IN = ""                              # the command that does it
    skills_dir = ".agents/skills"             # in the home
    others_servers = False                    # every session gets the tool servers of the user's own settings as well
    server_name = "{}"                        # what the CLI calls a server of config/mcp.json
    hook_says = 0                             # characters of a hook's text that reach the mind; 0 = no limit known

    # for scripts/setup.py: how a machine gets this program
    winget = ""                               # its package there, when the maker publishes one
    brew = ""                                 # and with Homebrew, on a Mac or on Linux ("--cask x" where it is one)
    npm = ""                                  # and there, for those that need Node
    script = ""                               # the maker's own install script, for a Mac and Linux
    places: tuple[Path, ...] = ()             # where installers put it, for when the PATH doesn't say
    account = ""                              # what a person must have to use it
    page = ""                                 # the maker's own instructions

    def __init__(self, cfg):
        self.cfg = cfg
        self.child: int | None = None         # the process of the turn that is running

    # ---- to write for each engine
    def turn(self, t: Turn) -> Result:
        """One turn in the agent's own session. Raises the errors above."""
        raise NotImplementedError

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        """One turn in a throwaway session that is NOT the agent: none of its orientation, tools or boot file, and
        hooks/housekeeping_guard.py as its guard. Where `can.clerk_servers`, it also takes `servers`, {name: {command, args}}."""
        raise NotImplementedError

    def files(self) -> dict[Path, object]:
        """What the CLI reads about this body: hooks, tool servers. {path: a dict to write as JSON, or text}.
        scripts/configure.py writes them; the body will not start without them."""
        return {}

    # ---- the same for all
    @classmethod
    def kind_of(cls, said: str) -> str | None:
        """network, service, signin, or None when the failure is something else."""
        for kind, pattern in (("network", cls.NETWORK), ("service", cls.SERVICE), ("signin", cls.SIGNIN)):
            if pattern.search(said or ""):
                return kind
        return None

    @classmethod
    def failure(cls, said: str, otherwise: str) -> BreathError:
        """The error a CLI's own words describe. An outage is asked about first: it may also say "try again"."""
        kind = cls.kind_of(said)
        if kind:
            return OutageError(otherwise, kind)
        return CapError(said) if cls.CAP.search(said) else BreathError(otherwise)

    @classmethod
    def lost(cls, said: str) -> BreathError | None:
        """The error when these words are about the session itself, else None."""
        if cls.IN_USE.search(said):
            return SessionInUse(said[-300:])
        if cls.MISSING.search(said):
            return SessionMissing(said[-300:])
        return None

    def install(self) -> list[str]:
        """Write what files() gives, where it is not so already. A file of somebody else's is kept beside it, once."""
        wrote = []
        for path, content in self.files().items():
            text = content if isinstance(content, str) else json.dumps(content, indent=2) + "\n"
            is_now = path.read_bytes() if path.is_file() else None
            if is_now == text.encode("utf-8"):
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            kept = path.with_name(path.name + ".before")
            if is_now is not None and not kept.exists():
                kept.write_bytes(is_now)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(text.encode("utf-8"))
            tmp.replace(path)
            wrote.append(str(path))
        return wrote

    boot_file = "AGENTS.md"                   # what the CLI reads in the home by itself

    def boot_trouble(self) -> str:
        """What is wrong with the boot file, or ""."""
        if (self.cfg.home / self.boot_file).is_file():
            return ""
        return f"there is no {self.boot_file} in {self.cfg.home}: {self.cli} will start knowing nothing about who it is"

    def started(self, pid: int | None) -> None:
        """Write down which process the breath is, so that a body that dies in the middle of one leaves its successor
        something to go by (procs.end_orphan). None: it has ended."""
        from ..procs import created
        self.child, note = pid, self.cfg.state_dir / "child.json"
        try:
            if pid:
                note.write_text(json.dumps({"pid": pid, "born": created(pid)}), encoding="utf-8")
            else:
                note.unlink(missing_ok=True)
        except OSError:
            pass

    def not_started(self, e: OSError) -> OutageError:
        return OutageError(f"{self.cli} could not be started: {e}", "program")

    @property
    def exe(self) -> str:
        return self.cfg.program or self.program

    @property
    def start(self) -> list[str]:
        """What a command line begins with. Not always one word: npm installs a .cmd, which Python can't start with
        arguments safely, so what is behind it is started."""
        return self.here(self.exe) or [self.exe]

    # ---- for whoever sets it up
    @classmethod
    def here(cls, program: str = "") -> list[str]:
        """How to start the program on this machine, or [] when it is not there. Where installers put it counts only for its
        own name: whoever names another program must never get this one instead."""
        name = program or cls.program
        return find_program(name, cls.places if name == cls.program else ()) if name else []

    @classmethod
    def signed_in(cls, start: list[str]) -> bool | None:
        """Whether someone is signed in. None: this program has no way to ask that costs nothing."""
        return None

    @classmethod
    def offers(cls, start: list[str]) -> list[tuple[str, str]]:
        """(name, what it is) of each mind that can be chosen. Empty: it can't be asked."""
        return [(v, k) for k, v in cls.minds.items()]

    def todo(self) -> list[str]:
        """What is still missing before a breath can be drawn, in words for the person who can change it."""
        if self.program and not self.here(self.exe):
            return [f"{self.exe} is not here: install {self.cli}, or set AGENT_PROGRAM to where it is"]
        return []

    def env(self) -> dict[str, str]:
        """The environment of a breath. Its tools and hooks find the body's folders here."""
        env = dict(os.environ)
        env.update(AGENT_HOME=str(self.cfg.home), AGENT_RUNTIME=str(self.cfg.runtime), AGENT_REPOS=str(self.cfg.repos),
                   AGENT_ARCHIVE=str(self.cfg.archive), AGENT_STATE_DIR=str(self.cfg.state_dir), AGENT_ENGINE=self.name,
                   AGENT_BODY_BREATH="1",     # the body logs prompts and replies itself; hooks stand down
                   PYTHONUTF8="1", PYTHONIOENCODING="utf-8", **({"AGENT_MIND": self.at_work} if self.at_work else {}))
        # The mind's commands have no use for the body's own keys. The tool server and the loop of the standalone engine take
        # them from the file themselves; one that is only in the user's environment has to stay, or those two would be without.
        for name in {*env.get("AGENT_FROM_ENV_FILE", "").split(","), *(k for k, v in paths.from_file().items() if v)} & BODYS_KEYS:
            env.pop(name, None)
        if paths.from_file().get("AGENT_KEYS_FILE") and paths.ENV_FILE.is_file():          # the same with where they lie: the guard and the tool server read it there
            env.pop("AGENT_KEYS_FILE", None)
        # Agent's own python first (on Windows the Store's alias would otherwise shadow it), then git and gh. Not in the room of a side job: whatever it
        # wrote there under the name of git or docker would be started in its place, outside of any sandbox.
        first = [] if os.environ.get("AGENT_ROOM") else [str(machine.venv_python(self.cfg.home).parent)]
        env["PATH"] = machine.search_path(first, env.get("PATH", ""))
        return env

    @property
    def clerks_room(self) -> Path:
        """Where housekeeping runs: no boot file above it, nothing of the agent's in it."""
        d = self.cfg.state_dir / "housekeeping"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def hook(self, script: str) -> str:
        """The command line that runs one of hooks/*.py."""
        # on Windows always in double quotes: a shell that reads it would eat the backslashes
        q = (lambda p: f'"{p}"') if machine.WINDOWS else shlex.quote
        return f"{q(self.cfg.python_bin)} {q(str(self.cfg.runtime / 'hooks' / script))}"

    def tool_servers(self) -> dict:
        """config/mcp.json with this body's paths in it. The same for every engine that reads the usual form."""
        names = {"{PYTHON}": self.cfg.python_bin, "{RUNTIME}": str(self.cfg.runtime), "{HOME}": str(self.cfg.home),
                 "{REPOS}": str(self.cfg.repos), "{STATE}": str(self.cfg.state_dir), "{ENGINE}": self.name}

        def fill(v):
            if isinstance(v, str):
                for a, b in names.items():
                    v = v.replace(a, b)
                return v
            return {k: fill(x) for k, x in v.items()} if isinstance(v, dict) else [fill(x) for x in v] if isinstance(v, list) else v
        return fill(json.loads((self.cfg.runtime / "config" / "mcp.json").read_text(encoding="utf-8")))

    @classmethod
    def foreign(cls, server: str) -> bool:
        """Whether this tool server came from the user's own settings or account, and Operator hasn't let it in. Two
        agents under one user would have each other's memory, messages and session. A mind asks for a tool by its
        name, so when its own server is down it takes the other's."""
        if not cls.others_servers:
            return False
        ours = json.loads((RUNTIME / "config" / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        welcome = {s.strip() for s in paths.ruled("AGENT_OTHER_SERVERS").split(",")}
        return "*" not in welcome and server not in {cls.server_name.format(s) for s in ours} | welcome

    @classmethod
    def users_servers(cls) -> list[str]:
        """The names of those servers, where it is known which file has them."""
        return []

    # ---- what a CLI keeps, where that is known
    @classmethod
    def transcript_dir(cls, home: Path) -> Path | None:
        """The folder of this home's transcripts, or None when they are not kept by folder. hooks/session_start.py
        writes down where each session's is, and memory_mcp/sessions.py reads that instead."""
        return None

    @classmethod
    def records(cls, home: Path) -> list[Path]:
        """Every folder in which the CLI keeps something of this home's sessions, for scripts/erase.py."""
        return [d for d in (cls.transcript_dir(home), cls.memory_dir(home)) if d]

    @classmethod
    def forget(cls, home: Path) -> None:
        """Delete what the CLI keeps of the sessions in a home that was there for a trial only. Nothing, where that can't be told from
        what it keeps of others."""

    @classmethod
    def read_transcript(cls, path: Path) -> Iterator[tuple[datetime, str, str]]:
        """(when, "Agent", "tool" or "tool (failed)", text) for what the mind said and did. Nothing, where the form is not known."""
        return iter(())

    @classmethod
    def record_is_read(cls) -> bool:
        """Whether read_transcript can read what this CLI keeps. Where it can't, the guard writes down the calls that it sees."""
        return cls.read_transcript.__func__ is not Engine.read_transcript.__func__

    @classmethod
    def memory_dir(cls, home: Path) -> Path | None:
        """Where the CLI keeps a memory of its own for sessions in this home. It is mirrored into the home."""
        return None

    def prune(self, now: datetime | None = None) -> str:
        """Delete what refused turns leave behind, if the CLI leaves anything."""
        return "nothing to prune on this engine"

    @classmethod
    def version(cls, exe: str) -> str:
        p = subprocess.run([*(cls.here(exe) or [exe]), "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, env=keyless())
        m = re.search(r"\d+\.\d+\.\d+", p.stdout or "")
        return m.group(0) if m else ""

    @classmethod
    def changes(cls, old: str, new: str) -> tuple[list[str] | None, int, str]:
        """(what was added between two versions, how many fixes, where to read more). None: it can't be told."""
        return None, 0, ""


# Where winget, npm, Homebrew and the makers' scripts put programs. A PATH that an installer has just changed reaches only
# programs started after it, and a service of the system may have a short one.
USUAL = tuple(Path.home() / "AppData" / d for d in ("Local/Microsoft/WinGet/Links", "Roaming/npm")) if machine.WINDOWS else (
    Path.home() / ".local" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/home/linuxbrew/.linuxbrew/bin"),
    Path.home() / ".npm-global" / "bin")


def find_program(name: str, places: tuple[Path, ...] = ()) -> list[str]:
    """The words that start a program, or []. The PATH is asked, then the places its installers use."""
    for d in USUAL:
        places += tuple(d / f"{name}{end}" for end in ((".exe", ".cmd") if machine.WINDOWS else ("",)))
    at = machine.which(name) or next((str(p) for p in places if p.is_file()), "")
    if not at:
        return []
    return _behind_shim(Path(at)) if machine.WINDOWS and at.lower().endswith((".cmd", ".bat")) else [at]


def _behind_shim(shim: Path) -> list[str]:
    """npm puts a .cmd on the PATH that starts node with a script, or an .exe, below its own folder. Windows hands a
    .cmd's arguments to cmd.exe, which reads quotes and percent signs in them its own way."""
    try:
        inside = re.findall(r'"%(?:~dp0|dp0%)\\?([^"%]+\.(?:exe|[cm]?js))"', shim.read_text(encoding="utf-8", errors="replace"), re.I)
    except OSError:
        inside = []
    target = next((t for t in reversed([shim.parent / i for i in inside]) if t.is_file() and t.name.lower() != "node.exe"), None)
    if target is None:
        return [str(shim)]
    if target.suffix.lower() == ".exe":
        return [str(target)]
    own = shim.parent / "node.exe"
    node = str(own) if own.is_file() else machine.which("node")
    return [node, str(target)] if node else [str(shim)]


def ask(start: list[str], *args: str, timeout: int = 60) -> subprocess.CompletedProcess | None:
    """Run the program with a question about itself. None when it can't be started or doesn't come back."""
    try:
        return subprocess.run([*start, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, cwd=str(Path.home()), env=keyless())
    except (OSError, subprocess.TimeoutExpired):
        return None


def local(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError):
        return None


# ------------------------------------------------------------------ one run of a CLI
def run_once(args: list[str], *, engine: Engine, prompt: str, cwd: Path, env: dict,
             timeout: int | None = None) -> subprocess.CompletedProcess:
    """One prompt in, all of the output at the end. Not subprocess.run: on Windows its time limit starts only once the
    program has read the whole prompt."""
    talk = Talk(engine, args, cwd, env, timeout)
    try:
        talk.write(prompt.encode("utf-8"))
        talk.close()
        out = b"".join(talk.lines())
        code, err = talk.end()
    except BaseException:
        if pid := getattr(talk.proc, "pid", None):
            procs.end_tree(pid)                   # a command that it had running would go on without it
        talk.kill()
        raise
    return subprocess.CompletedProcess(args, code, out, err.encode("utf-8"))


class Talk:
    """What the CLI is told goes in at its stdin; what it prints comes out line by line. A prompt never goes on the
    command line: Windows allows about 32,000 characters there, and a long message would not fit."""

    def __init__(self, engine: Engine, args: list[str], cwd: Path, env: dict, timeout: int | None = None):
        self.engine, self.timeout, self.errs = engine, timeout, []
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         cwd=str(cwd), env=env)
        except OSError as e:
            raise engine.not_started(e) from e
        engine.started(getattr(self.proc, "pid", None))
        self.started, self._out, self._in = time.monotonic(), queue.Queue(), queue.Queue()
        self.broken = False
        threading.Thread(target=self._feed, name="breath-in", daemon=True).start()
        threading.Thread(target=self._pump, name="breath-out", daemon=True).start()
        threading.Thread(target=lambda: self.errs.extend(self.proc.stderr), name="breath-err", daemon=True).start()

    def _pump(self) -> None:
        for raw in self.proc.stdout:
            self._out.put(raw)
        self._out.put(None)

    def _feed(self) -> None:
        """Writing has a thread of its own: a CLI that doesn't read would hold up whoever writes, past any time limit."""
        try:
            while (data := self._in.get()) is not None:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            self.proc.stdin.close()
        except (OSError, ValueError):
            self.broken = True

    @property
    def age(self) -> float:
        return time.monotonic() - self.started

    def write(self, data: bytes) -> bool:
        self._in.put(data)
        return not self.broken

    def close(self) -> None:
        self._in.put(None)

    def lines(self) -> Iterator[bytes]:
        """Each line as it comes, and b"" for each second without one."""
        last = time.monotonic()
        while True:
            try:
                line = self._out.get(timeout=1.0)
            except queue.Empty:
                line = b""
            if line is None:
                return
            if line:
                last = time.monotonic()
            elif self.proc.poll() is not None and time.monotonic() - last > 5:
                return             # it has exited, and something it started still holds the pipe
            yield line
            if self.timeout and self.age > self.timeout:
                raise TimeLimit(f"run stopped by the configured time limit ({self.timeout}s)")

    def end(self) -> tuple[int, str]:
        """(exit code, stderr)"""
        try:
            code = self.proc.wait(timeout=LAST_WORD_S)
        except subprocess.TimeoutExpired:         # it has said everything and will not go: keep what it said
            log.warning("the CLI had not exited %ss after its last word; stopped", LAST_WORD_S)
            self.proc.kill()
            code = 0
        self.engine.started(None)
        return code, b"".join(self.errs).decode("utf-8", "replace")

    def kill(self) -> None:
        self.proc.kill()
        self.engine.started(None)
