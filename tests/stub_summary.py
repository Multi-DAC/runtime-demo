"""Housekeeping path: Opus in --bare mode summarises a copied daily log into a stub home."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from dataclasses import replace
from datetime import date
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
sys.stdout.reconfigure(encoding="utf-8")

from body.config import load  # noqa: E402
from body.housekeeping import daily_summary  # noqa: E402


def main() -> int:
    home = Path(tempfile.mkdtemp(prefix="agent-stubsum-"))
    (home / "memory").mkdir()
    src = Path(r"C:\Users\user\agent\memory\2026-09-04.md")
    shutil.copy2(src, home / "memory" / "2026-09-04.md")
    os.environ["AGENT_HOME"] = str(home)
    cfg = replace(load(), home=home, state_dir=home / "state")
    (home / "state").mkdir(exist_ok=True)
    print("result:", daily_summary(cfg, date(2026, 9, 4)))
    out = home / "memory" / "daily-summaries" / "2026-09-04.md"
    if out.exists():
        text = out.read_text(encoding="utf-8")
        print(f"--- summary ({len(text)} chars) ---")
        print(text)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
