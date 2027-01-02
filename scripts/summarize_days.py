"""Generate prose daily summaries for a date range through the housekeeping path (Opus, not Agent).
Skips days that already have a summary or no log.

    python scripts/summarize_days.py 2026-08-15 2026-09-04
"""
from __future__ import annotations

import sys
import time
from datetime import date, timedelta
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
sys.stdout.reconfigure(encoding="utf-8")

from body.config import load  # noqa: E402
from body.housekeeping import daily_summary  # noqa: E402


def main() -> int:
    start, end = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
    cfg = load()
    d = start
    while d <= end:
        t0 = time.time()
        try:
            result = daily_summary(cfg, d)
        except Exception as e:  # noqa: BLE001
            result = f"error: {e}"
        print(f"{d}: {result} ({time.time() - t0:.0f}s)", flush=True)
        d += timedelta(days=1)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
