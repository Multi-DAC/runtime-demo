"""PreCompact hook: leave a mark in the daily log so a compaction is visible in the record."""
import json
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

try:
    payload = json.load(sys.stdin)
except Exception:  # noqa: BLE001
    payload = {}
try:
    from body import daylog
    daylog.append("body", f"context compacted ({payload.get('trigger', 'auto')})")
except Exception:  # noqa: BLE001
    pass
sys.exit(0)
