"""Stop hook: when the body did not run this breath (e.g. Operator at the terminal), log Agent's reply.

The body logs replies itself and sets AGENT_BODY_BREATH=1 in the child's environment, so this hook
only acts when that variable is absent.
"""
import os
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks")]

if os.environ.get("AGENT_BODY_BREATH") == "1":
    sys.exit(0)
try:
    import wire
    from body import daylog, engines
    path = Path(wire.read().transcript)
    last_at, last = None, []
    for at, who, text in engines.active().read_transcript(path) if path.is_file() else ():
        if who == "Agent":
            last_at, last = (at, [text]) if at != last_at else (at, [*last, text])
    if last:
        daylog.append("Agent", "\n".join(last))
except Exception:  # noqa: BLE001
    pass
sys.exit(0)
