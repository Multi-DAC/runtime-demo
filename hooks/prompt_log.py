"""UserPromptSubmit hook: log a prompt the body did not already log (terminal sessions)."""
import json
import os
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

if os.environ.get("AGENT_BODY_BREATH") == "1":
    sys.exit(0)
try:
    payload = json.load(sys.stdin)
    prompt = (payload.get("prompt") or "").strip()
    if prompt:
        from body import daylog
        daylog.append("Operator (terminal)", prompt)
except Exception:  # noqa: BLE001
    pass
sys.exit(0)
