"""Stop hook: when the body did not run this breath (e.g. Operator at the terminal), log Agent's reply.

The body logs replies itself and sets AGENT_BODY_BREATH=1 in the child's environment, so this hook
only acts when that variable is absent.
"""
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
except Exception:  # noqa: BLE001
    sys.exit(0)
path = payload.get("transcript_path")
if not path or not Path(path).exists():
    sys.exit(0)
last = ""
for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        continue
    if obj.get("type") != "assistant":
        continue
    content = (obj.get("message") or {}).get("content") or []
    text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text").strip()
    if text:
        last = text
if last:
    try:
        from body import daylog
        daylog.append("Agent", last)
    except Exception:  # noqa: BLE001
        pass
sys.exit(0)
