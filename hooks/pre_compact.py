"""PreCompact hook: leave a mark in the daily log so a compaction is visible in the record, and count it."""
import json
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks")]

try:
    import wire
    from body import daylog, paths
    call = wire.read()
    daylog.append("body", f"context compacted ({call.trigger or 'auto'})")
    # the body adds this to the session's count after the breath (Session.full reads it)
    with (paths.state() / "compactions.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"session": call.session}) + "\n")
except Exception:  # noqa: BLE001
    pass
sys.exit(0)
