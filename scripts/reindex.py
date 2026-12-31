"""Write today's and yesterday's sessions into memory/sessions/, then build the index again. The drive "reindex" does it at
night; run it by hand after changing much in the home."""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body.machine import QUIET  # noqa: E402


def main() -> int:
    code = 0
    for script, *args in (["sessions.py", date.today().isoformat()], ["sessions.py", (date.today() - timedelta(days=1)).isoformat()],
                          ["index.py", "build"]):
        code = subprocess.run([sys.executable, str(RUNTIME / "memory_mcp" / script), *args], stdin=subprocess.DEVNULL,
                              env={**os.environ, "PYTHONUTF8": "1"}, **QUIET).returncode
    return code


if __name__ == "__main__":
    sys.exit(main())
