"""Run the unit tests in several processes at once.   python tests/run.py [-j N] [word ...]

Each worker takes every Nth test, so the slow ones spread out. Give words to run only the tests whose names hold one.
Every tests/test_*.py is a plain module of test_* functions; none needs a model or a network."""
from __future__ import annotations

import contextlib
import importlib
import io
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find(words: list[str]) -> list[tuple[str, str]]:
    names = [(p.stem, ln.split("(")[0][4:]) for p in sorted(HERE.glob("test_*.py"))
             for ln in p.read_text(encoding="utf-8").splitlines() if ln.startswith("def test_")]
    return [n for n in names if not words or any(w in f"{n[0]}.{n[1]}" for w in words)]


def worker(k: int, n: int, words: list[str]) -> int:
    """What a test prints is shown only when it fails: many of them break things on purpose, and the body says so."""
    sys.path[:0] = [str(HERE.parent), str(HERE)]
    failed = 0
    for mod, name in find(words)[k::n]:
        t, said = time.monotonic(), io.StringIO()
        try:
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                getattr(importlib.import_module(mod), name)()
            print(f"PASS {time.monotonic() - t:6.1f}s {mod}.{name}", flush=True)
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {time.monotonic() - t:6.1f}s {mod}.{name}\n{said.getvalue()[-3000:]}\n{traceback.format_exc()}", flush=True)
    return failed


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = [a for a in sys.argv[1:] if a != "-v"]
    if args[:1] == ["--worker"]:
        return min(worker(int(args[1]), int(args[2]), args[3:]), 100)
    n = min(4, max(1, (os.cpu_count() or 2) // 4))      # a home computer is doing other things too; -j for more
    if args[:1] == ["-j"]:
        n, args = int(args[1]), args[2:]
    t = time.monotonic()
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    ps = [subprocess.Popen([sys.executable, __file__, "--worker", str(k), str(n), *args], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env) for k in range(n)]
    out = [p.communicate()[0].decode("utf-8", "replace") for p in ps]
    lines = [ln for o in out for ln in o.splitlines()]
    passed, failed = (sum(ln.startswith(w) for ln in lines) for w in ("PASS ", "FAIL "))
    if "-v" in sys.argv:
        print("\n".join(lines))
    else:
        print("\n".join(ln for o in out for ln in o.splitlines() if not ln.startswith("PASS ")).strip())
    short = len(find(args)) - passed - failed          # a worker that died takes its tests with it: say so
    print(f"{passed} passed, {failed} failed{f', {short} NOT RUN' if short else ''} in {time.monotonic() - t:.0f}s, {n} workers")
    return 1 if failed or short else 0


if __name__ == "__main__":
    sys.exit(main())
