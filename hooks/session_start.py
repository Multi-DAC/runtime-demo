"""SessionStart hook: inject the orientation on a fresh session, or the short one after a compaction.
Nothing on resume."""
import json
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        payload = {}
    source = payload.get("source", "startup")
    if source == "resume":
        return 0
    try:
        from body.boot import compose
        context = compose(after_compaction=(source == "compact"))
    except Exception as e:  # noqa: BLE001
        context = (f"# Orientation failed to compose ({type(e).__name__}: {e}).\n"
                   "Read memory/handoff.md yourself and use the timeline tool.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
