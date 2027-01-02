"""PreToolUse guard for housekeeping sessions, which are NOT Agent.

A clerical session (summaries, rollups, skill mining) may write only into its output folders in
Agent's home, and read only in that home. Everything else on the machine is off limits, and it has
no shell at all. A brief tells it what to do; this is what makes the brief a boundary.

This is also the list of its tools: one that isn't here is refused, whatever the CLI offers.

A side job or a second look (body/side.py) is held by the same hook. It lives in a room of its own, which is its home here, and AGENT_ROOM
says what it may do there: work (write in it), web, commands (the one tool that runs them shut in).
"""
import os
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks")]
import refuse_when_broken  # noqa: E402, F401

import guard  # noqa: E402
import wire  # noqa: E402
from body import paths  # noqa: E402

HOME = paths.home().resolve()
ALLOWED = [
    HOME / "memory" / "daily-summaries",
    HOME / "memory" / "weekly-summaries",
    HOME / "memory" / "monthly-summaries",
    HOME / "tools" / "skill-drafts",
]
SEARCHERS = {"Glob", "Grep", "LS", "glob", "grep", "list_directory", "list_dir", "grep_search", "find_by_name"}
READERS = {"read_file", "view_file", "list_dir", "find_by_name", "grep_search", "finish", "wait", "wait_5_seconds",       # agy
           "Read", "Glob", "Grep", "LS", "TodoWrite", "StructuredOutput",                          # Claude Code, the Copilot CLI, direct
           "ToolSearch",                                                                           # fetches the description of a tool; the call to that tool comes here too
           "grep", "todo_write", "glob", "list_directory"}                                         # Grok Build, Qwen Code


WEB = {"WebSearch", "WebFetch", "web_search", "web_fetch", "google_web_search", "search_web", "read_url_content"}
ROOM = set(filter(None, os.environ.get("AGENT_ROOM", "").split("+")))


def reason(call: wire.Call) -> str | None:
    cwd = call.cwd or os.getcwd()
    if call.server:
        return None if call.server == "room" and "commands" in ROOM else f"no {call.tool} in a clerical session"
    if call.kind == "shell":
        return "no shell in a clerical session"
    if call.kind == "write":
        bad = [p for p in call.paths if not guard.within(p, cwd, ([HOME] if "work" in ROOM else []) if ROOM else ALLOWED)]
        if bad or not call.paths:
            return f"write to {', '.join(bad) or 'a place it did not name'}"
        if ROOM:
            from body.side import orders_for_a_cli
            if bad := [p for p in call.paths if orders_for_a_cli(Path(p))]:
                return f"{', '.join(bad)} is a name under which a CLI would take it for its orders; give it another"
    elif "web" in ROOM and (call.tool in WEB or call.tool in ("Agent", "Task") and call.args.get("subagent_type") == "web-fetch"):
        return None                                       # the second: Claude Code may offer no tool for pages but a helper of that name. What it calls comes here too
    elif call.tool not in READERS:
        return f"no {call.tool} in a clerical session"
    elif call.kind in ("read", "list"):
        if bad := [p for p in call.paths if not guard.within(p, cwd, (HOME, paths.state().resolve() / "housekeeping"))]:
            return f"{call.kind} of {', '.join(bad)}, which is not in the home"
        if ROOM and call.tool in SEARCHERS and not any(guard.within(p, cwd, (HOME,)) for p in (*call.paths, cwd)):
            return f"this search would start in another folder, and find nothing: give {HOME}, or a folder in it, as its path"
        return guard.reads_keys(call.paths, cwd) if call.kind == "read" else None
    return None


def main() -> int:
    try:
        call = wire.read()
    except wire.Unreadable as e:
        return wire.refuse_unread(e)
    why = reason(call)
    here = f"you have the files in {HOME} and nothing else" if ROOM else "housekeeping sessions may only write summaries and skill drafts"
    return call.refuse(f"BLOCKED: {here} ({why}).") if why else call.allow()


if __name__ == "__main__":
    sys.exit(main())
