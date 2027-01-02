"""Write today's sessions into memory/sessions/, and those of every day that has been missed, then build the index again. The drive
"reindex" does it at night; run it by hand after changing much in the home."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body.machine import QUIET  # noqa: E402


def main() -> int:
    """The index is built even when the sessions could not be written, and that they were not is said all the same."""
    codes = [subprocess.run([sys.executable, str(RUNTIME / "memory_mcp" / script), *args], stdin=subprocess.DEVNULL,
                            env={**os.environ, "PYTHONUTF8": "1"}, **QUIET).returncode for script, *args in (["sessions.py", "night"], ["index.py", "build"])]
    return next(filter(None, codes), 0)


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
