"""PreToolUse guard for housekeeping sessions, which are NOT Agent.

A clerical session (summaries, rollups, skill mining) may write only into its output folders in
Agent's home. Everything else in the home, the runtime, and the machine is off limits, and it has
no shell at all. A brief tells it what to do; this is what makes the brief a boundary.

This is also the list of its tools: one that isn't here is refused, whatever the CLI offers.
"""
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks")]
import refuse_when_broken  # noqa: E402, F401

import wire  # noqa: E402
from body import paths  # noqa: E402

HOME = paths.home().resolve()
ALLOWED = [
    HOME / "memory" / "daily-summaries",
    HOME / "memory" / "weekly-summaries",
    HOME / "memory" / "monthly-summaries",
    HOME / "tools" / "skill-drafts",
]
READERS = {"read_file", "view_file", "list_dir", "find_by_name", "grep_search", "finish", "wait", "wait_5_seconds",       # agy
           "Read", "Glob", "Grep", "LS", "TodoWrite", "StructuredOutput",                          # Claude Code, the Copilot CLI, direct
           "grep", "todo_write", "glob", "list_directory"}                                         # Grok Build, Qwen Code


def _allowed(path: str) -> bool:
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return False
    return any(p == a or p.is_relative_to(a) for a in ALLOWED)


def reason(call: wire.Call) -> str | None:
    if call.kind == "shell":
        return "no shell in a clerical session"
    if call.kind == "write":
        bad = [p for p in call.paths if not _allowed(p)]
        if bad or not call.paths:
            return f"write to {', '.join(bad) or 'a place it did not name'}"
    elif call.tool not in READERS:
        return f"no {call.tool} in a clerical session"
    return None


def main() -> int:
    try:
        call = wire.read()
    except wire.Unreadable as e:
        return wire.refuse_unread(e)
    why = reason(call)
    return call.refuse(f"BLOCKED: housekeeping sessions may only write summaries and skill drafts ({why}).") if why else call.allow()


if __name__ == "__main__":
    sys.exit(main())
