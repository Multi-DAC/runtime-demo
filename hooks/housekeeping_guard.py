"""PreToolUse guard for housekeeping sessions, which are NOT Agent.

A clerical session (summaries, rollups, skill mining) may write only into its output folders in
Agent's home. Everything else in the home, the runtime, and the machine is off limits, and it has
no shell at all. A brief tells it what to do; this is what makes the brief a boundary.
"""
import json
import os
import sys
from pathlib import Path

HOME = Path(os.environ.get("AGENT_HOME", r"C:\Users\user\agent")).resolve()
ALLOWED = [
    HOME / "memory" / "daily-summaries",
    HOME / "memory" / "weekly-summaries",
    HOME / "memory" / "monthly-summaries",
    HOME / "tools" / "skill-drafts",
]
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}


def _allowed(path: str) -> bool:
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return False
    return any(p == a or p.is_relative_to(a) for a in ALLOWED)


def deny(reason: str) -> int:
    print(f"BLOCKED: housekeeping sessions may only write summaries and skill drafts ({reason}).", file=sys.stderr)
    return 2


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        return 0
    tool = payload.get("tool_name", "")
    inp = payload.get("tool_input") or {}
    if tool in SHELL_TOOLS:
        return deny("no shell in a clerical session")
    if tool in WRITE_TOOLS:
        fp = inp.get("file_path") or inp.get("notebook_path") or ""
        if not fp or not _allowed(fp):
            return deny(f"write to {fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
