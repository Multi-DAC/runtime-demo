"""Run the agent's runtime and look after it.   python scripts/start.py

  exit 0   it was stopped               -> stop
  exit 2   refused: another body runs   -> stop, and say so
  exit 3   it asked for a restart       -> start again at once (the agent's restart_body tool)
  other    it crashed                   -> start again, waiting longer each time; ten in a row and it stays down until the
                                           pilot light looks. Half an hour of running well starts the count again

It needs nothing of the body's own code, so that it runs when that is broken."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent


LINE = r"""\s*(?:export\s+)?AGENT_STATE_DIR\s*=\s*(?:(["'])(.*?)\1\s*(?:\#.*)?|(.*?)(?:\s+\#.*)?|\#.*)\s*"""


def _state() -> Path:
    """As body/paths.py has it: the environment, then the .env."""
    at = os.environ.get("AGENT_STATE_DIR", "")
    try:
        for line in (RUNTIME / ".env").read_text(encoding="utf-8-sig", errors="replace").splitlines() if not at else ():
            if m := re.fullmatch(LINE, line):
                at = (m[2] if m[1] else m[3] or "").strip()
    except OSError:
        pass
    return Path(at) if at else RUNTIME / "state"


STATE = _state()
CONSOLE = STATE / "console.log"
KEEP = 5_000_000
WAITS, MOST, WELL_S = (10, 10, 60, 60, 60, 300), 10, 1800


class Console:
    """What the body prints goes to state/console.log and to whoever is looking. One older file is kept."""

    def __init__(self) -> None:
        STATE.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def write(self, data: bytes) -> None:
        with self.lock:
            try:
                if CONSOLE.is_file() and CONSOLE.stat().st_size > KEEP:
                    CONSOLE.replace(CONSOLE.with_name("console.log.1"))
                with CONSOLE.open("ab") as f:
                    f.write(data)
            except OSError:
                pass
        if sys.stdout is not None:                # pythonw has none
            try:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            except (OSError, ValueError):
                pass

    def say(self, text: str) -> None:
        self.write(f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} {text} =====\n".encode())


def python() -> str:
    p = RUNTIME / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(p) if p.is_file() else sys.executable


def alone(path: Path):
    """The file, locked, or None while another process has it. The system lets go of it when that one ends, however it ends. (The body's own is
    in body/machine.py.)"""
    f = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def undo_what_was_not_tested(say) -> None:
    """A body that died while a change to it was being tested (body/apply.py) has left the change in and the originals in the state folder. They go
    back before it starts again: what is in may be what killed it. The body tells of it later."""
    notes = sorted((STATE / "applying").glob("*/undo.json"))
    if not notes:
        return
    held = alone(STATE / "applying.lock")
    if held is None:
        return say("the runtime is at work on a change; nothing is undone")                # this start is one too many, and will find that out
    for note in notes:
        try:
            row, left = json.loads(note.read_text(encoding="utf-8")), []
            for name, was_there in row["had"].items():
                try:
                    if was_there:
                        shutil.copyfile(note.parent / "backup" / name, RUNTIME / name)
                    else:
                        (RUNTIME / name).unlink(missing_ok=True)
                except OSError:
                    left.append(name)
            if not left:
                note.replace(note.with_name("undone.json"))
            say(f"proposal {row['pid']} was in but not tested when the runtime ended; its {len(row['had'])} file(s) are as they were before"
                + (f", except {', '.join(left)}" if left else ""))
        except (OSError, ValueError, LookupError, AttributeError, TypeError) as e:
            say(f"what {note} says could not be undone: {e}")
    held.close()


def main() -> int:
    console, crashes = Console(), 0
    child: list[subprocess.Popen] = []
    ended = threading.Event()

    def stop(*_) -> None:
        ended.set()
        for p in child:
            if p.poll() is None:
                p.terminate()

    signal.signal(signal.SIGTERM, stop)
    for s in ("SIGINT", "SIGBREAK") if os.name == "nt" else ("SIGINT",):
        signal.signal(getattr(signal, s), lambda *_: ended.set() if os.name == "nt" else stop())   # there both reach the body too
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "AGENT_BODY_BREATH": "1"}
    if (RUNTIME / ".env").is_file():
        env.pop("AGENT_ENV_FILE", None)          # it is for the tests; whoever could set it would name another Operator
    while True:
        began = time.monotonic()
        undo_what_was_not_tested(console.say)
        console.say("the runtime starts")
        # without a console here, it gets one that nobody sees, and so does all that it starts
        hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" and sys.stdout is None else {}
        p = subprocess.Popen([python(), "-u", str(RUNTIME / "body" / "main.py")], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, env=env, cwd=str(RUNTIME), **hidden)
        child[:] = [p]
        if ended.is_set():
            stop()

        def relay(out=p.stdout) -> None:
            for line in out:
                console.write(line)
        reader = threading.Thread(target=relay, daemon=True)
        reader.start()
        while True:
            try:
                code = p.wait(timeout=1)          # not for ever: on Windows that would not let a Ctrl+C through
                break
            except subprocess.TimeoutExpired:
                continue
        reader.join(timeout=5)                    # something the body started may still hold its output
        up = time.monotonic() - began
        console.say(f"it ended with {code} after {up:.0f}s")
        if ended.is_set() or code == 0:
            return 0
        if code == 2:
            console.say("another runtime holds the lock; this one stays down")
            return 2
        if code == 3:
            console.say("a restart was asked for")
            ended.wait(3)
            continue
        crashes = 1 if up >= WELL_S else crashes + 1
        if crashes >= MOST:
            console.say(f"it crashed {crashes} times in a row; it stays down. See {CONSOLE}")
            return code if 0 < code < 256 else 1
        wait = WAITS[min(crashes, len(WAITS)) - 1]
        console.say(f"it crashed; start {crashes + 1} of {MOST} in {wait}s")
        if ended.wait(wait):
            return 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
