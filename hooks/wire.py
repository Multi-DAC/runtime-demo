"""What a CLI sends a hook, and what it wants back.

Every hook reads one Call and answers through it, so the rules are written once and hold on every engine. The form of
the input says which CLI is asking; nothing has to be configured.

  snake   Claude Code and the Codex CLI: {"hook_event_name", "tool_name", "tool_input", ...}. Exit code 2 with the
          reason on stderr refuses a call. The Copilot CLI, Qwen Code and the body's own loop send the same.
  grok    Grok Build: the same with other names, {"hookEventName", "hook_event_name", "toolName", "toolInput", ...}
  camel   the Antigravity CLI: {"hookEventName", "toolCall": {"name", "args"}, ...}. {"decision": "deny"} refuses one.
          Its input also holds the user's last message (lastUserInput): only `toolCall` may be judged."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field

SHELLS = {"Bash": ("bash",), "PowerShell": ("ps",), "Monitor": ("bash",),
          "run_command": ("ps",), "send_command_input": ("ps",),             # agy, on Windows: Windows PowerShell 5
          "run_terminal_command": ("ps", "bash"), "run_terminal_cmd": ("ps", "bash"),          # Grok Build
          "run_shell_command": ("ps", "bash"),                                                  # Qwen Code
          "write_bash": ("bash",), "write_powershell": ("ps",),                                 # the Copilot CLI
          "shell": ("ps", "bash"), "exec_command": ("ps", "bash"), "local_shell": ("ps", "bash"), "write_stdin": ("ps", "bash")}
EITHER = ("ps", "bash")                                  # which of the two reads a command is not said
if os.name != "nt":                                      # away from Windows there is one kind, unless the name says otherwise
    EITHER = ("bash",)
    SHELLS = {k: v if "powershell" in k.lower() else EITHER for k, v in SHELLS.items()}
TYPED = {"send_command_input", "write_stdin", "write_bash", "write_powershell"}            # text for a program that already runs; it may be empty
COMMANDS = ("command", "CommandLine", "cmd")             # what the argument with the command is called
WRITERS = {"Edit", "Write", "MultiEdit", "NotebookEdit",
           "write_file", "edit_file", "sed_file", "multi_replace_file_content", "notebook_edit", "write_to_file",
           "replace_file_content", "apply_patch", "search_replace", "edit", "create"}
READERS = {"Read", "NotebookRead", "Grep", "read_file", "view_file", "view", "read_many_files", "grep_search", "grep"}
LISTERS = {"Glob", "LS", "glob", "list_dir", "list_directory", "find_by_name"}             # names, not what is in them
PROGRAMS = {"exec", "run_program", "use_tool"}           # they run a program that calls other tools: nothing in the call says which
TWICE = {"codex", "copilot"}                             # they call their shell Bash, whichever it is
WRITES = re.compile(r"write|edit|creat|delet|remov|renam|move|replac|patch", re.I)       # a file tool this list doesn't know
PATCHED = re.compile(r"^[ \t]*\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)


class Unreadable(Exception):
    pass


@dataclass
class Call:
    dialect: str = "snake"
    event: str = ""
    tool: str = ""                                       # as the CLI names it
    kind: str = "other"                                  # shell, write, read, list, or other
    command: str = ""
    shells: tuple[str, ...] = ()                         # what will read the command; both where that isn't known
    paths: list[str] = field(default_factory=list)       # the files a write or a read names
    server: str = ""                                     # the tool server that is asked, as the CLI names it
    cwd: str = ""
    session: str = ""
    transcript: str = ""
    source: str = ""                                     # of a SessionStart: startup, resume, clear, compact
    prompt: str = ""
    trigger: str = ""
    args: dict = field(default_factory=dict)             # as the CLI gave them

    def refuse(self, reason: str) -> int:
        """Print the refusal and return the exit code."""
        if self.dialect == "camel":
            print(json.dumps({"decision": "deny", "reason": reason}))
            return 0
        if self.dialect == "grok":                       # it would show the mind only the first line of stderr
            print(json.dumps({"decision": "deny", "reason": reason}))
        print(reason, file=sys.stderr)
        return 2

    def allow(self) -> int:
        if self.dialect == "camel":
            print(json.dumps({"decision": "allow"}))
        return 0

    def add_context(self, text: str) -> int:
        """Put text before the mind as its session opens."""
        if self.dialect == "camel":
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": text}}]}))
        else:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))
        return 0


def _strings(args: dict, *parts: str) -> list[str]:
    """The texts under names like these; some tools take a list of files, or of {"path": …}."""
    out = []
    for k, v in args.items():
        if any(p in k.lower() for p in parts):
            out += [s for s in (v if isinstance(v, list) else [v]) if isinstance(s, str) and s]
        if isinstance(v, list):
            out += [s for one in v if isinstance(one, dict) for s in _strings(one, *parts)]
    return out


def _command(said, shells: tuple[str, ...]) -> tuple[tuple[str, ...], str]:
    """(what reads it, the text). A list names its own shell: ["bash", "-lc", "rm x"]."""
    if not isinstance(said, list):
        return shells, said if isinstance(said, str) else ""
    words = [str(w) for w in said]
    exe = re.split(r"[\\/]", words[0])[-1].lower().removesuffix(".exe") if words else ""
    for k, w in enumerate(words[1:-1], 1):
        if exe in ("bash", "sh", "zsh") and re.fullmatch(r"-\w*c", w):
            return ("bash",), words[k + 1]
        if exe in ("powershell", "pwsh") and w.lower() in ("-command", "-c"):
            return ("ps",), " ".join(words[k + 1:])
    return ("ps",) if exe in ("powershell", "pwsh") else ("bash",), subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)


def parse(p: dict) -> Call:
    if not isinstance(p, dict):
        raise Unreadable("not an object")
    if "toolName" in p or "hookEventName" in p and "hook_event_name" in p:
        if p.get("toolInputTruncated"):
            raise Unreadable(f"the arguments of {p.get('toolName')}, which were cut short")
        c = Call("grok", p.get("hook_event_name") or "", str(p.get("toolName") or ""), cwd=p.get("cwd") or "", session=p.get("sessionId") or "",
                 source=p.get("source") or "", prompt=p.get("prompt") or "", trigger=p.get("trigger") or "")
        args = p.get("toolInput") or {}
    elif "hookEventName" in p or "toolCall" in p:
        tc = p.get("toolCall") or {}
        c = Call("camel", p.get("hookEventName") or "", str(tc.get("name") or ""), cwd=p.get("cwd") or "",
                 session=p.get("conversationId") or "", transcript=p.get("transcriptPath") or "", source=p.get("source") or "")
        args = tc.get("args") or {}
    else:
        c = Call("snake", p.get("hook_event_name") or "", str(p.get("tool_name") or ""), cwd=p.get("cwd") or "",
                 session=p.get("session_id") or "", transcript=p.get("transcript_path") or "", source=p.get("source") or "",
                 prompt=p.get("prompt") or "", trigger=p.get("trigger") or "")
        args = p.get("tool_input") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            if not PATCHED.search(args):
                raise Unreadable(f"the arguments of {c.tool}") from None
            args = {"input": args}
    if not isinstance(args, dict):
        raise Unreadable(f"the arguments of {c.tool}")
    c.args = args
    if c.dialect == "camel":
        c.server = str(args.get("ServerName") or "")
    elif c.tool.startswith("mcp__"):
        c.server = c.tool.split("__")[1]
    elif c.dialect == "grok" and "__" in c.tool:
        c.server = c.tool.split("__")[0]
    if c.tool in PROGRAMS and not c.server:
        raise Unreadable(f"what {c.tool} would run")
    said = next((args[k] for k in COMMANDS if args.get(k)), None)
    if c.tool in SHELLS or said and not c.server and c.tool not in WRITERS:        # a tool nobody listed that takes a command is a shell
        shells = SHELLS.get(c.tool, EITHER)
        if c.tool == "Bash" and os.environ.get("AGENT_ENGINE") in TWICE:
            shells = EITHER                              # it may call its shell that whichever it is
        c.kind, (c.shells, c.command) = "shell", _command(said, shells)
        c.command = c.command or "\n".join(_strings(args, "input", "text", "chars"))
        if not c.command.strip() and c.tool not in TYPED:
            raise Unreadable(f"{c.tool} names no command")
        c.paths = PATCHED.findall(c.command)
        there = next(iter(_strings(args, "cwd", "workdir", "working_dir")), "")
        c.cwd = os.path.join(c.cwd, there) if there else c.cwd            # it may be relative to the session's
    elif c.tool in WRITERS:
        c.kind = "write"
        c.paths = PATCHED.findall(str(args.get("command") or args.get("input") or args.get("patch") or "")) or _strings(args, "path", "file")
    elif c.tool in READERS:
        c.kind, c.paths = "read", _strings(args, "path", "file")
    elif c.tool in LISTERS:
        c.kind, c.paths = "list", _strings(args, "path", "file", "dir", "pattern")
    elif not c.server and WRITES.search(c.tool) and (named := _strings(args, "path", "file")):
        c.kind, c.paths = "write", named
    return c


def read(stream=None) -> Call:
    """The call on stdin. Raises Unreadable: a guard that can't read what it is asked must refuse, not wave it through."""
    try:
        raw = (stream or sys.stdin.buffer).read()
        return parse(json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw))
    except (ValueError, AttributeError, TypeError) as e:
        raise Unreadable(f"{type(e).__name__}: {e}") from e


def refuse_unread(e: Exception) -> int:
    """No telling who asked, so the refusal is given in both forms."""
    reason = f"BLOCKED: the guard could not read this call ({str(e)[:200]}), so it is refused"
    print(json.dumps({"decision": "deny", "reason": reason}))
    print(reason, file=sys.stderr)
    return 2
