"""Run the unit tests in several processes at once.   python tests/run.py [-j N] [word ...]

Each worker takes every Nth test, so the slow ones spread out. Give words to run only the tests whose names hold one.
Every tests/test_*.py is a plain module of test_* functions; none needs a model or a network.

Proposals are tested in the live runtime, so a worker sees nothing of the agent's: its home, its state and its .env are
replaced by a folder that is thrown away. A test that forgets to bring its own home writes there."""
from __future__ import annotations

import contextlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent


def find(words: list[str]) -> list[tuple[str, str]]:
    names = [(p.stem, ln.split("(")[0][4:]) for p in sorted(HERE.glob("test_*.py"))
             for ln in p.read_text(encoding="utf-8").splitlines() if ln.startswith("def test_")]
    return [n for n in names if not words or any(w in f"{n[0]}.{n[1]}" for w in words)]


LIMIT_S = int(os.environ.get("RUNTIME_TESTS_LIMIT_S", "900"))
REAL = {"claude", "agy", "codex", "grok", "copilot", "qwen"}


class NoRealMind(subprocess.Popen):
    """A test that misses its stand-in would start the real CLI: a paid session that may do anything, this suite included.
    That happened once. So a worker can't start one, whatever its tests say."""

    def __init__(self, args, *more, **kw):
        words = [args] if isinstance(args, (str, os.PathLike)) else list(args)[:2]
        if hit := REAL & {Path(str(w)).stem.lower() for w in words}:
            raise AssertionError(f"a test tried to start the real {', '.join(hit)}")
        super().__init__(args, *more, **kw)


def worker(k: int, n: int, words: list[str]) -> int:
    """What a test prints is shown only when it fails: many of them break things on purpose, and the body says so."""
    sys.path[:0] = [str(HERE.parent), str(HERE)]
    subprocess.Popen, failed = NoRealMind, 0
    for mod, name in find(words)[k::n]:
        t, said = time.monotonic(), io.StringIO()
        print(f"RUN {mod}.{name}", flush=True)
        try:            # some tests change the environment and don't put it back
            with mock.patch.dict(os.environ), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                getattr(importlib.import_module(mod), name)()
            _left_nothing()
            print(f"PASS {time.monotonic() - t:6.1f}s {mod}.{name}", flush=True)
        except unittest.SkipTest as why:
            print(f"SKIP {mod}.{name}: {why}", flush=True)
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {time.monotonic() - t:6.1f}s {mod}.{name}\n{said.getvalue()[-3000:]}\n{traceback.format_exc()}", flush=True)
    return failed


def _left_nothing() -> None:
    """A test that saves settings without a .env of its own writes them for all that come after it, and one of those then fails for no reason of its own."""
    paths = sys.modules.get("body.paths")
    if paths and paths.ENV_FILE.is_file() and paths.ENV_FILE == Path(os.environ["AGENT_ENV_FILE"]):
        paths.ENV_FILE.unlink()
        paths._dotenv.cache_clear()
        raise AssertionError("it wrote into the settings that all tests share: give it its own with mock.patch.object(paths, 'ENV_FILE', …)")


def _nowhere(d: Path) -> dict[str, str]:
    for name in ("home", "state", "repos", "archive", "post", "tmp"):
        (d / name).mkdir(parents=True)
    return {"AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_REPOS": str(d / "repos"),
            "AGENT_ARCHIVE": str(d / "archive"), "AGENT_POSTBOX": str(d / "post"), "AGENT_ENV_FILE": str(d / "none"), "AGENT_KEYS_FILE": str(d / "no-keys"),
            "AGENT_PROGRAM": "no-such-program", "AGENT_WATCH_RUNTIME": "0", **{k: str(d / "tmp") for k in ("TEMP", "TMP", "TMPDIR")}}


def _heard(p: subprocess.Popen, until: float) -> str:
    """All that a worker said. One that hangs is ended, and the test it hung in is the last it named."""
    try:
        return p.communicate(timeout=max(until - time.monotonic(), 1))[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        sys.path.insert(0, str(HERE.parent))
        from body.procs import end_tree
        end_tree(p.pid)
        said = p.communicate()[0].decode("utf-8", "replace")
        last = [ln for ln in said.splitlines() if ln.startswith("RUN ")][-1:] or ["RUN nothing"]
        return f"{said}\nFAIL {LIMIT_S:6.1f}s {last[0][4:]}\n\nit hung, and was ended after {LIMIT_S}s\n"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = [a for a in sys.argv[1:] if a != "-v"]
    if args[:1] == ["--worker"]:
        return min(worker(int(args[1]), int(args[2]), args[3:]), 100)
    if os.environ.get("RUNTIME_TESTS_RUNNING"):
        print("this suite is running already, further up: a test has started something that started it again")
        return 1
    n = min(4, max(1, (os.cpu_count() or 2) // 4))      # a home computer is doing other things too; -j for more
    if args[:1] == ["-j"]:
        n, args = int(args[1]), args[2:]
    t, there = time.monotonic(), set(os.listdir(HERE.parent)) | {"state"}
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "RUNTIME_TESTS_RUNNING": "1"}
    env = {k: v for k, v in env.items() if not k.startswith(("AGENT_", "TELEGRAM_", "DISCORD_", "SLACK_", "MATRIX_", "SIGNAL_", "EMAIL_"))}
    with tempfile.TemporaryDirectory(prefix="agent-tests-", ignore_cleanup_errors=True) as tmp:
        ps = [subprocess.Popen([sys.executable, __file__, "--worker", str(k), str(n), *args], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env=env | _nowhere(Path(tmp) / str(k))) for k in range(n)]
        out = [_heard(p, t + LIMIT_S) for p in ps]
    lines = [ln for o in out for ln in o.splitlines()]
    passed, failed, skipped = (sum(ln.startswith(w) for ln in lines) for w in ("PASS ", "FAIL ", "SKIP "))
    if "-v" in sys.argv:
        print("\n".join(lines))
    else:
        print("\n".join(ln for o in out for ln in o.splitlines() if not ln.startswith(("PASS ", "RUN ", "SKIP "))).strip())
    short = len(find(args)) - passed - failed - skipped          # a worker that died takes its tests with it: say so
    print(f"{passed} passed, {failed} failed{f', {skipped} not for this computer' if skipped else ''}{f', {short} NOT RUN' if short else ''} in {time.monotonic() - t:.0f}s, {n} workers")
    if left := sorted(set(os.listdir(HERE.parent)) - there):
        print(f"while the tests ran, {', '.join(left)} came into the runtime's folder: a test that writes should write into a folder of its own")
    return 1 if failed or short or left and os.environ.get("CI") else 0


if __name__ == "__main__":
    sys.exit(main())
