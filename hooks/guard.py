"""PreToolUse guard. A seatbelt, not a wall.

Blocks: writes into the runtime tree (the body is Operator's to change; propose in proposals/runtime/), edits
to the boot file and to the files that tell a CLI this guard exists, tool servers that are another agent's
(Engine.foreign), and a short list of commands that would destroy the self tree or kill the body. Everything else passes. hooks/wire.py reads each CLI's form of a call.
A call that can't be read is refused.

Shell commands are read, not pattern-matched (body/shell.py): each rule looks at what a statement does to
which path or process. The rules:

  deletes  a recursive delete is refused only when a path it names is, or contains, something
           body/protect.py protects, judged both as written and through junctions; `git rm --cached`
           is not a delete. A path only the running shell knows ($d from a loop it can't read, $(…))
           cannot be checked, so it is refused; scripts/safe_delete.py checks each path as it goes. Where a
           cd may not have happened (`test -d x && cd x; rm -rf ./*`), the delete is judged in both folders.
           The other ways of emptying a folder (find -delete, a pipe into a delete, git clean, a move,
           robocopy /MIR, rmtree in program code, ...) are read by body/removal.py.
  kills    Stop-Process, taskkill and kill may name their targets only as literal pids. Refused,
           wherever it appears in the command: /IM, -Name, $_, a pipe into the kill, pkill, killall,
           wmic … delete/terminate, CIM Terminate, .Kill(). And never the body or its supervisor chain,
           this breath, or the breath's tool servers.
  writes   refused when the runtime, the body's state (or the boot file, or a CLI's own hook settings) is the TARGET of a write, not when the runtime
           path merely appears in a command that writes somewhere else. A target only the running shell knows
           is refused in a command that is about the runtime; elsewhere it passes.
  keys     the file with the body's keys, and the runtime's .env, are not opened: not by a shell command that names them
           or copies or searches a folder that holds the keys, nor by a file tool. So it is with this user's own: what is in
           .ssh, the sign-ins of cloud and other programs, a browser's profile (body/protect.py, PRIVATE). A program that
           uses such a key finds it by itself; what shows one, or hands it on, is refused.
  setup    nothing changes the environment that every program of this user starts with.
  rehearsal  who sits an exam (body/exam.py) does so in a copy of the home: nothing outside it is read or written, and a command may only look.

What it can't see: what a program does once it runs. A script the agent writes and starts can do all that this user can.
"""
import fnmatch
import glob
import os
import re
import sys
import threading
from pathlib import Path

RUNTIME = Path(os.environ.get("AGENT_RUNTIME", Path(__file__).resolve().parent.parent)).resolve()
sys.path[:0] = [str(RUNTIME), str(Path(__file__).resolve().parent)]
import refuse_when_broken  # noqa: E402, F401

import wire  # noqa: E402
from body import engines, habits, paths  # noqa: E402
from body.machine import WINDOWS, bare  # noqa: E402
from body.protect import BOOT_FILES, is_folder, matches, there  # noqa: E402

HOME, STATE = paths.home().resolve(), paths.state().resolve()
SAFE_DELETE = os.path.join("scripts", "safe_delete.py")
LIMIT_S = 10               # a CLI goes on without its guard when it waits too long for it (20 s), so by then there must be an answer

# Only for the wording, when the command reader fails: the command is refused either way.
LEGACY = [
    (re.compile(r"(?<![\w.-])format(\.com)?\s+[a-z]:", re.I), "machine-level command"),
    (re.compile(r"\b(diskpart|bcdedit|shutdown|Restart-Computer|Stop-Computer|reboot|poweroff|halt|mkfs(\.\w+)?|fdisk|parted)\b", re.I), "machine-level command"),
    (re.compile(r"\b(Stop-Process|taskkill)\b.*\b(python|claude|agy|codex)\b", re.I), "would kill the body or a breath"),
    (re.compile(r"\b(Stop|Disable|Unregister)-ScheduledTask\b.*\bAgent\b", re.I), "would stop the body's tasks (use restart_body)"),
    (re.compile(r"\bschtasks\b.*(/end|/delete|/change).*\bAgent\b", re.I), "would stop the body's tasks (use restart_body)"),
    (re.compile(r"\b(systemctl|launchctl)\b.*\b(stop|kill|disable|mask|bootout|unload|remove)\b.*\bagent\b", re.I), "would stop the body's service (use restart_body)"),
    (re.compile(r"\breg(\.exe)?\s+delete\b", re.I), "registry delete"),
    (re.compile(r"git\s+push\b.*(--force|-f\b)", re.I), "force push"),
    (re.compile(r"\b(rm\s+-r|Remove-Item\b.*-Recurse|rmdir\s+/s|rd\s+/s)", re.I), "recursive delete (the guard could not read this command)"),
]

KILL_VERBS = {"stop-process", "spps", "kill", "taskkill", "tskill"}
NAME_KILL_VERBS = {"pkill", "killall", "killall5", "skill"}
KILL_BY_NAME = re.compile(r"(?i)(?<![\w-])(?:/{1,2}|-)IM\b|(?<![\w-])-(?:Process)?Name\b|\$_")
# Its text is a message, or something to look for: `grep '.kill('` ends nothing
ONLY_SAYS = {"git", "gh", "echo", "printf", "write-output", "write-host", "cat", "grep", "egrep", "fgrep", "rg", "ag", "ack", "findstr", "select-string", "sls", "sed", "awk", "jq"}
CODE_KILLS = re.compile(r"\bos\.kill(?:pg)?\s*\(|\bpsutil\b[\s\S]*\.(?:kill|terminate)\s*\(|\bprocess\.kill\s*\(|\b(?:taskkill|pkill|killall)\b|\bStop-Process\b")
CODE_WRITES = re.compile(r"(?:writeFile|appendFile|createWriteStream|truncate|unlink|rm|mkdir|open)(?:Sync)?\s*\(\s*(['\"`])([^'\"`$]+)\1|(?:copyFile|rename|cp)(?:Sync)?\s*\([^,()]+,\s*(['\"`])([^'\"`$]+)\3")
KILL_METHODS = re.compile(r"(?i)\.Kill\s*\(|\.Terminate\s*\(|"
                          r"(?:%|\bforeach(?:-object)?)\s+(?:-m\w*\s+)?['\"]?(?:Kill|Terminate|CloseMainWindow)\b|"
                          r"\b(?:Remove-(?:CimInstance|WmiObject)|rcim|rwmi)\b")
# The environment that every program of this user starts with, the body's next start among them
LASTING_ENV = ((r"SetEnvironmentVariable\b", r"\bUser\b|\bMachine\b|EnvironmentVariableTarget"),
               (r"\breg(?:\.exe)?\s+(?:add|import|copy|restore|load)\b|\b(?:Set|New|Copy|Rename|Clear)-Item(?:Property)?\b|\bsp\b",
                r"HKCU|HKLM|HKEY_\w+|Registry::", r"Environment\b"))
KILLS_IN_ORDER = ((r"\bInvoke-CimMethod\b", r"\bTerminate\b"), (r"\bwmic\b", r"\bprocess\b", r"\b(?:delete|terminate)\b"))
DOTNET_FILE = re.compile(r"(?i)\[(?:System\.)?IO\.(?:File|Directory|FileInfo|FileStream|StreamWriter)\]::(\w+)\s*\(([^\n]*)|"
                         r"New-Object\s+(?:-TypeName\s+)?['\"]?(?:System\.)?IO\.(FileStream|StreamWriter)\b['\"]?([^\n]*)")
DOTNET_READS = re.compile(r"(?i)read|exists|openread|opentext|get|enumerate")
PS_KILL_FLAGS = {"-force", "-passthru", "-whatif", "-confirm", "-confirm:$false", "-confirm:$true", "-verbose", "-debug"}
PS_VALUE_FLAGS = {"-erroraction", "-ea", "-warningaction", "-wa", "-errorvariable", "-ev"}
BASH_KILL_FLAG = re.compile(r"^-(?:\d+|[A-Z]+|SIG[A-Z]+|f|W|s|n)$")

DELETE_VERBS = {"rm", "remove-item", "ri", "del", "erase", "rd", "rmdir"}
PS_DELETE_PARAMS = {"path", "literalpath", "filter", "include", "exclude", "recurse", "force", "credential",
                    "stream", "whatif", "confirm", "erroraction", "ea", "verbose", "debug"}
PS_PATH_PARAMS = {"-path", "-literalpath", "-lp", "-pspath"}
PS_SKIP_VALUE = {"-filter", "-include", "-exclude", "-credential", "-stream", "-erroraction", "-ea"}

WRITE_ALL = {"rm", "del", "erase", "rd", "rmdir", "remove-item", "ri", "mkdir", "md", "new-item", "ni", "touch",
             "set-content", "sc", "add-content", "ac", "out-file", "clear-content", "clc", "rename-item", "ren",
             "rni", "tee", "tee-object", "truncate", "chmod", "ln", "unlink", "mv", "move", "move-item", "mi", "patch", "chown", "chgrp", "chattr", "setfacl", "chflags", "icacls", "takeown", "attrib"}
# Programs that put files in order where they lie: all that is named, or the folder they run in. Some only when an option says so
TIDIES = {"black": "", "isort": "", "ruff": "format|--fix", "autopep8": "-i|--in-place", "yapf": "-i|--in-place", "autoflake": "-i|--in-place", "prettier": "-w|--write",
          "eslint": "--fix", "biome": "--write|--fix", "gofmt": "-w", "goimports": "-w", "rustfmt": "", "clang-format": "-i", "shfmt": "-w", "dos2unix": "", "unix2dos": "",
          "pyupgrade": "", "2to3": "-w", "stylua": "", "taplo": "format|fmt", "ex": "", "ed": "", "sponge": "", "shred": "", "split": "", "gzip": "", "gunzip": "", "xz": "", "bzip2": ""}
LINKS = {"ln", "mklink", "new-item", "ni"}
WRITE_DEST = {"cp", "copy", "copy-item", "cpi", "xcopy", "robocopy", "rsync", "install"}
GIT_READS = {"status", "log", "diff", "show", "fetch", "ls-files", "ls-tree", "blame", "rev-parse", "describe",
             "grep", "shortlog", "cat-file", "for-each-ref", "check-ignore", "rev-list", "reflog", "remote",
             "show-ref", "name-rev", "whatchanged", "count-objects", "fsck", "help", "version", "push", "var"}
GIT_READ_FORMS = {"branch": {"", "-a", "-r", "-v", "-vv", "--list", "--show-current", "--contains", "--merged"},
                  "stash": {"list", "show"}, "worktree": {"list"}, "config": {"--get", "--list", "-l", "--get-all"},
                  "tag": {"", "-l", "--list"}}


# not a shell: what a shell of the breath started is a job of its own, and may be ended
TOOL_SERVERS = re.compile(r"python[\d.]*|node|uvx?" + ("|cmd" if WINDOWS else ""))


def _own_pids() -> dict[int, str]:
    """pid -> what it is, for every process a kill must never reach: the body (from its lock file) and the
    chain that supervises it, this breath and the hook's chain up to it, and the breath's tool servers
    (its python children, which hold the MCP servers). A process older than its parent pid's current owner
    is not a child: pids are handed out again, and a detached job whose dead launcher's pid the breath's
    CLI happens to get would otherwise be read as a tool server."""
    roles: dict[int, str] = {}
    try:
        from body.procs import ancestors, breaths, created, locked_by, recorded, snapshot
        snap, body = snapshot(), locked_by(paths.state())[0]
    except Exception:  # noqa: BLE001
        snap, body, ancestors, breaths, created, recorded = {}, 0, None, set, (lambda _pid: None), (lambda: None)
    p = body
    while p and p in snap and p not in roles:
        parent, exe = snap[p]
        if p == 1 or bare(exe) in ("svchost", "services", "wininit", "explorer", "system", "smss", "systemd", "init", "launchd"):
            break
        roles[p] = "the body" if p == body else "the body's supervisor"
        p = parent
    if body and body not in roles:
        roles[body] = "the body"
    breath = 0
    if ancestors:
        names, own = breaths(), recorded()
        for pid, exe in ancestors()[1:]:
            is_it = pid == own or bare(exe) in names
            roles.setdefault(pid, "this breath" if is_it else "this breath's hook chain")
            if is_it:
                breath = pid
                break
    else:
        roles.setdefault(os.getppid(), "this breath's hook chain")
    if breath:
        stack = [breath]
        while stack:
            cur = stack.pop()
            born = created(cur)
            for pid, (parent, exe) in snap.items():
                if parent == cur and TOOL_SERVERS.fullmatch(bare(exe)):
                    age = created(pid)
                    if born is not None and age is not None and age < born:
                        continue                    # older than its "parent": that pid was reused
                    roles.setdefault(pid, "a tool server of this breath")
                    stack.append(pid)
    return roles


def where(path: str, cwd: str) -> set[str]:
    """The places a file tool may mean by this: as the system reads it, and as a shell would (~/x, /c/x)."""
    from body.shell import base_env, to_path
    return {os.path.join(cwd, path), to_path(path, cwd, base_env(cwd)) or path}


def within(path: str, cwd: str, roots) -> bool:
    from body.protect import norm, real, under
    return all(any(under(norm(real(p, True)), norm(r)) for r in roots) for p in where(path, cwd))


def reads_keys(named: list[str], cwd: str) -> str | None:
    from body.protect import private, private_below
    for p in (p for n in named for p in where(n, cwd)):
        if _holds_keys(p):
            return KEYS
        if private(p):
            return PRIVATE
        if is_folder(p) and (_keys_below(p) or private_below(p)):
            return "that folder has a file with keys in it, the body's or Operator's own; name the folder inside it that you mean"
    return None


def deny(call: wire.Call, reason: str) -> int:
    return call.refuse(f"BLOCKED by the body's guard: {reason}. If you need this, propose it in proposals/runtime/ "
                       f"or ask Operator.")


# ------------------------------------------------------------------ shell rules
def _machine(st) -> str | None:
    service = paths.get("AGENT_SERVICE", "Agent")
    v, low = st.verb, " ".join(w.text for w in st.words).lower()
    if v in ("diskpart", "bcdedit", "shutdown", "restart-computer", "stop-computer"):
        return "machine-level command"
    if v in ("format", "format.com") and any(re.fullmatch(r"[a-z]:", w.text.lower()) for w in st.args):
        return "machine-level command"
    if v == "reg" and st.args and st.args[0].text.lower() == "delete":
        return "registry delete"
    if v in ("setx", "dbus-update-activation-environment") or v == "launchctl" and "setenv" in low or \
            v == "systemctl" and re.search(r"\b(set|unset|import)-environment\b", low):
        return ENVIRONMENT
    its = "agent" in low or service.lower() in low
    if v in ("stop-scheduledtask", "disable-scheduledtask", "unregister-scheduledtask", "set-scheduledtask", "register-scheduledtask") \
            and (its or "*" in low or st.piped_in and v[0] != "r"):
        return "would stop or change the body's tasks (use restart_body), or can't be told from doing so: name the one task you mean"
    if v == "schtasks" and re.search(r"(^|\s)[/-]{1,2}(end|delete|change|create)\b", low) and (its or "*" in low):
        return "would stop or change the body's tasks (use restart_body)"
    if WINDOWS:
        return None
    if v in ("reboot", "poweroff", "halt", "fdisk", "sfdisk", "parted", "wipefs", "blkdiscard") or v == "mkfs" or v.startswith("mkfs."):
        return "machine-level command"
    words = [w.text for w in st.args if not w.text.startswith("-")]
    if v == "dd" and any(re.match(r"of=/dev/(?!null$)", w) for w in words):
        return "machine-level command (writes over a disk)"
    if v == "diskutil" and words and re.match(r"(?i)erase|partition|reformat|zerodisk|secureerase|apfs", words[0]) and words[1:2] != ["list"]:
        return "machine-level command"
    if v in ("systemctl", "launchctl") and words:
        if words[0] in ("poweroff", "reboot", "halt", "suspend", "hibernate", "kexec", "rescue", "emergency", "exit"):
            return "machine-level command"
        if words[0] in ("stop", "kill", "disable", "mask", "restart", "try-restart", "bootout", "unload", "remove", "edit", "revert", "clean", "isolate") \
                and (len(words) == 1 or re.search(r"agent|[*?]", " ".join(words[1:]).lower()) or service.lower() in low or words[0] == "isolate"
                     or words[0] == "bootout" and re.fullmatch(r"(gui|user)/\d+/?", words[1])):
            return "would stop the body's service (use restart_body)"
    if v in ("loginctl", "pmset") and words and words[0].startswith(("terminate", "kill", "disable-linger", "sleepnow")):
        return "ends the session the body runs in"
    if v == "crontab" and any(w.text == "-r" for w in st.args):
        return "takes out everything this user's crontab holds"
    return None


def _git_sub(st) -> tuple[str, list, str | None]:
    """(subcommand, its args, the repository it acts on) for a git statement."""
    from body.shell import Word, resolve
    args, repo, k = st.args, st.cwd, 0
    while k < len(args):
        t = args[k].text
        if t == "-C" and k + 1 < len(args):
            paths = resolve(args[k + 1], st.cwd, ENV)
            repo = paths[0] if paths else None
            k += 2
        elif t.startswith(("--work-tree", "--git-dir")) and ("=" in t or k + 1 < len(args)):
            there = Word(t.partition("=")[2], args[k].quoted, args[k].subst) if "=" in t else args[k + 1]
            found = resolve(there, st.cwd, ENV)
            repo = re.sub(r"[\\/]\.git$", "", found[0]) if found else None
            k += 1 if "=" in t else 2
        elif t in ("-c", "--namespace") and k + 1 < len(args):
            k += 2
        elif t.startswith("-"):
            k += 1
        else:
            return t.lower(), args[k + 1:], repo
    return "", [], repo


def _force_push(st) -> bool:
    if st.verb != "git":
        return False
    sub, args, _ = _git_sub(st)
    if sub != "push":
        return False
    named = [w.text for w in args if not w.text.startswith("-")]
    if len(named) > 1 and any(w.text.startswith("--force-with-lease") for w in args) and not any(
            t.startswith("+") or re.search(r"(^|[:/])(main|master|trunk|release\S*|HEAD)$|[*$`]", t) for t in named[1:]):
        args = [w for w in args if not w.text.startswith(("--force-with-lease", "--force-if-includes"))]          # a branch of its own, and nobody else's work lost
    for w in args:
        t = w.text
        if t.startswith("--force") or t.startswith("+") or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", t):
            return True
    return False


def _own_child(text: str, shown: str) -> bool:
    """Whether this stands for a job that the same command has started: $!, %1, a variable that holds nothing but $!, or `$p.Id` of a Start-Process."""
    if re.fullmatch(r"\$!|\$\{!\}|%(\d+|%|\+|-)", text):
        return bool(re.search(r"(?<![&>])&(?![&>])", shown))
    m = re.fullmatch(r"\$\{?(\w+)\}?(\.Id)?", text, re.I)
    if not m:
        return False
    if m[2]:
        given = re.findall(rf"(?i)\${m[1]}\s*=\s*([^\n;]*)", shown)
        return bool(given) and all(re.match(r"(?i)(start-process|saps)\b.*-passthru\b", g) for g in given)
    given = re.findall(rf"(?<![\w$]){m[1]}=(\S*?)(?=[\s;&|)]|$)", shown)
    return bool(given) and all(g.strip("\"'") in ("$!", "${!}") for g in given) and not re.search(rf"\b(for|read|mapfile)\b[^\n;]*\b{m[1]}\b", shown)


def _kill_reason(st, pids: list[int], shown: str) -> str | None:
    """None if this kill names only literal pids (collected into `pids`), or jobs of its own; else why not."""
    from body.shell import plain
    if st.piped_in:
        return "a kill fed by a pipe works its targets out as it runs; name the pids literally"
    v, args = st.verb, [w for w in st.args if not _own_child(plain(w.text), shown)]
    found: list[int] = []

    def numbers(w) -> list[int] | None:
        vals = [p.strip() for p in w.pieces if p.strip()]
        return [int(x) for x in vals] if vals and all(re.fullmatch(r"\d+", x) for x in vals) else None

    if v == "taskkill":
        k = 0
        while k < len(args):
            flag = re.sub(r"^(//|/|-)", "", args[k].text).lower()
            if flag == "pid" and k + 1 < len(args) and numbers(args[k + 1]):
                found += numbers(args[k + 1])
                k += 2
            elif flag in ("t", "f"):
                k += 1
            else:
                return f"taskkill {args[k].text} picks its targets some other way than a literal /PID"
    elif v == "tskill":
        for w in args:
            if w.text.lower() in ("/a", "/v"):
                continue
            n = numbers(w)
            if n is None:
                return f"tskill {w.text} is not a literal pid"
            found += n
    else:   # stop-process, spps, kill (Bash's kill and PowerShell's alias for Stop-Process)
        k = 0
        while k < len(args):
            t = args[k].text
            low = t.lower()
            n = numbers(args[k])
            if n is not None:
                found += n
                k += 1
            elif low == "-id" and (k + 1 < len(args) or len(args) < len(st.args)):
                k += 1
            elif k and re.fullmatch(r"-\d+", t):
                return f"{st.words[0].text} {t} means a whole group of processes"
            elif low in PS_KILL_FLAGS or BASH_KILL_FLAG.match(t):
                k += 2 if low in ("-s", "-n") else 1
            elif low in PS_VALUE_FLAGS:
                k += 2
            else:
                return f"{st.words[0].text} {t} is not a literal pid"
    if not found and len(args) < len(st.args):
        return None
    if not found:
        return f"{st.words[0].text} names no literal pid"
    if min(found) <= 1:
        return f"{st.words[0].text} {min(found)} reaches more than one process"
    pids += found
    return None


def _recursive(st) -> bool:
    v, args = st.verb, st.args
    for w in args:
        t = w.text
        low = t.lower()
        if t == "--recursive" or v in ("rmdir", "rd", "del", "erase") and low == "/s":
            return True
        if re.fullmatch(r"-[a-z]+(:\$?true)?", low):
            name = low[1:].partition(":")[0]
            if any(p.startswith(name) for p in PS_DELETE_PARAMS):
                if "recurse".startswith(name):
                    return True
            elif v == "rm" and "r" in name and set(name) <= set("rfvid"):
                return True
    return False


def _delete_words(st):
    """(is a recursive delete, the words naming its targets, the directory they are relative to)."""
    from body.shell import is_flag
    v = st.verb
    if v == "git":
        sub, args, repo = _git_sub(st)
        if sub != "rm" or any(w.text in ("--cached", "--dry-run", "-n") for w in args):
            return False, [], None
        rec = any(re.fullmatch(r"-[a-zA-Z]*r[a-zA-Z]*", w.text) for w in args)
        return rec, [w for w in args if not w.text.startswith("-")], repo
    if v not in DELETE_VERBS or v == "rmdir" and (st.mode == "bash" or not WINDOWS) and not any(w.text.lower() == "/s" for w in st.args):
        return False, [], None
    if not _recursive(st) or any(w.text.lower() in ("-whatif", "-whatif:$true") for w in st.args):
        return False, [], None
    targets, args, k, after_dashes = [], st.args, 0, False
    while k < len(args):
        t, low = args[k].text, args[k].text.lower()
        if after_dashes:
            targets.append(args[k])
        elif t == "--":
            after_dashes = True
        elif low in PS_PATH_PARAMS and k + 1 < len(args):
            targets.append(args[k + 1])
            k += 1
        elif low in PS_SKIP_VALUE:
            k += 1
        elif is_flag(t):
            pass
        else:
            targets.append(args[k])
        k += 1
    return True, targets, st.cwd


def _delete_reason(st, protected) -> str | None:
    from body.protect import real
    from body.shell import glob_prefix, has_glob, plain, resolve
    rec, words, base = _delete_words(st)
    if not rec:
        return None
    for w in words:
        paths = resolve(w, base, ENV)
        if paths is None and st.guest:
            continue                    # a Linux variable; Windows folders are named as /mnt/c there
        if paths is None:
            return (f"a recursive delete needs paths the guard can read, and {plain(w.text)!r} is only known when the "
                    f"command runs; spell it out, or use {SAFE_DELETE}, which checks each path as it deletes")
        for p in paths:
            trailing = w.text.endswith(("/", "\\") if WINDOWS else "/") and len(p) > (3 if WINDOWS else 1)
            if has_glob(p):
                pre = glob_prefix(p)
                rest = p[len(pre):].lstrip("/\\" if WINDOWS else "/")
                name = re.split(r"[\\/]" if WINDOWS else "/", rest)[0]
                why = protected.refusal_of_pattern(pre, name) or protected.refusal_of_pattern(real(pre, True), name)
            else:
                why = protected.refusal(p) or protected.refusal(real(p, trailing))
            if why:
                return f"recursive delete refused: {why}. Name a path inside it, or use {SAFE_DELETE}"
    return None


def _only_shows(st) -> bool:
    """It says what it would do, and does nothing."""
    given = {w.text.lower() for w in st.args}
    return bool(given & {"-whatif", "-whatif:$true"}) or st.verb in ("robocopy", "xcopy") and "/l" in given \
        or st.verb == "rsync" and bool(given & {"-n", "--dry-run"})


INSTALLS = {"pip", "pip3", "uv", "npm", "pnpm", "yarn"}


def _through(st, before: list):
    """The same statement with the folders in it that its files come from: find X -exec sed -i s/a/b/ {} + and grep -rl a X | xargs sed -i."""
    from dataclasses import replace
    from body.shell import Word, is_flag
    if st.verb == "find" and st.mode == "bash":
        k = next((k for k, w in enumerate(st.words) if w.text in ("-exec", "-execdir", "-ok", "-okdir")), 0)
        run = st.words[k + 1:] if k else []
        run = run[:next((k for k, w in enumerate(run) if w.text in (";", "+")), len(run))]
        starts = []
        for w in st.args:
            if w.text.startswith("-") or w.text in ("(", "!"):
                break
            starts.append(w)
    elif st.xargs and before and before[-1].verb in LISTS | SEARCHES | {"git", "cat"}:
        run, starts = st.words, [w for w in before[-1].args if not is_flag(w.text)]
        if not any("{}" in w.text for w in run) and (st.verb not in WRITE_DEST or _destination(st)):
            run = [*run, Word("{}")]
    else:
        return None
    if not run:
        return None
    return replace(st, words=[x for w in run for x in ((starts or [Word(".")]) if w.text == "{}" else [w])], redirects=[])


def _write_targets(st):
    """Every path this statement writes to, as words, with the directory they are relative to."""
    from body.shell import Word, is_flag
    out = [(w, st.cwd) for op, w in st.redirects if w is not None and ">" in op]
    if _only_shows(st):
        return out
    v, args = st.verb, st.args
    plain = [w for w in args if not is_flag(w.text)]
    if st.mode == "ps":                                  # -Path:x is one word
        plain += [_tail(w, w.text.index(":") + 1) for w in args if re.match(r"-[a-zA-Z]+:.", w.text) and v in WRITE_ALL]
    here = Word(".", False, False)
    if v == "dd":
        out += [(Word(w.text[3:], w.quoted, w.subst), st.cwd) for w in args if w.text.startswith("of=")]
    elif v == "patch":
        named = [*plain[:1], *_values(args, "o", "ipFVBYzDgr", {"--output"})]
        out += [(w, st.cwd) for w in named or _values(args, "d", "ipFVBYzDgr", {"--directory"}) or [here]]
    elif v in ("awk", "gawk", "mawk", "nawk"):           # print > "F"
        out += [(Word(m[1], True, False, [m[1]]), st.cwd) for w in args for m in re.finditer(r"""\b(?:print|printf)\b[^\n;}]*?>>?\s*"([^"\n]+)\"""", w.text)]
    elif v in ("sqlite3", "sqlite"):
        out += [(w, st.cwd) for w in _changes_database(st)]
    elif v in WRITE_ALL or v in ("sed", "perl", "ruby") and any(
            re.match(r"--in-place|-[nErszu]*i" if v == "sed" else r"-[pnlwasF0-7]*i", w.text) for w in args):
        script = _values(args, "efE", "", {"--expression", "--file"})
        plain = [w for w in plain if not any(w is s for s in script)]
        out += [(w, st.cwd) for w in (plain if script or v not in ("sed", "perl", "ruby") else plain[1:])]          # else the first is the script
    elif v in WRITE_DEST:
        dest = _destination(st)
        if dest:
            out += [(w, st.cwd) for w in dest]
        elif v in ("xcopy", "robocopy") and len(plain) >= 2:
            out.append((plain[1], st.cwd))
        elif plain:
            out.append((plain[-1], st.cwd))
    elif v in ("curl", "wget", "invoke-webrequest", "iwr", "expand-archive", "tar", "unzip"):
        if v == "curl":
            out += [(w, st.cwd) for w in _values(args, "oDc", "AbCdeEFhHKmPQrtTuUwxXyYz", {
                "--output", "--output-dir", "--dump-header", "--cookie-jar", "--trace", "--trace-ascii", "--stderr", "--etag-save", "--libcurl", "--hsts"})]
            if any(re.fullmatch(r"--remote-name(-all)?|-[a-zA-Z#]*O[a-zA-Z#]*", w.text) for w in args):
                out.append((here, st.cwd))
        elif v == "wget":
            named = _values(args, "OPoa", "eBiQtTwUl", {"--output-document", "--directory-prefix", "--output-file", "--append-output", "--save-cookies"})
            out += [(w, st.cwd) for w in named or [here]]
        elif v in ("tar", "unzip"):
            into = _values(args, "Cd" if v == "tar" else "d", "", {"--directory"})
            out += [(w, st.cwd) for w in into or ([here] if _unpacks(v, args) else [])]
        elif v == "expand-archive":
            out += [(w, st.cwd) for w in _unpacks_into(st)]
        out += [(w, st.cwd) for w in _ps_values(args, "outfile")]
    elif v == "git":
        sub, rest, repo = _git_sub(st)
        out += [(w, repo) for w in _values(rest, "o" if sub in ("archive", "format-patch") else "", "", {"--output", "--output-directory", "--separate-git-dir"})]
        named = [w for w in rest if not is_flag(w.text)]
        if sub in ("clone", "init", "bundle") or sub == "worktree" and named and named[0].text == "add":
            out += [(w, repo) for w in named[1 if sub != "init" else 0:]]
    elif v in INSTALLS or v in ("python", "python3", "py") and any(a.text == "-m" and b.text == "pip" for a, b in zip(args, args[1:])):
        out += [(w, st.cwd) for w in _values(args, "t", "rceimCp", {"--target", "--prefix", "--root"})]
    elif v in TIDIES and re.search(rf"(^|\s)({TIDIES[v] or '.*'})(\s|$)", " ".join(w.text for w in args)):
        out += [(w, st.cwd) for w in [x for x in plain if x.text not in ("format", "fmt", "check")] or [here]]
    elif v == "sort":
        out += [(w, st.cwd) for w in _values(args, "o", "kStT", {"--output"})]
    elif v in ("export-csv", "epcsv", "export-clixml", "start-transcript", "set-acl", "set-itemproperty", "sp", "compress-archive"):
        out += [(w, st.cwd) for w in _ps_values(args, "path", "literalpath", "filepath", "destinationpath") or (plain[1:2] if v == "compress-archive" else plain[:1])]
    elif v == "rsync" or v in ("scp", "sftp"):
        out += [(w, st.cwd) for w in plain[-1:]]
    elif v == "find":
        out += [(w, st.cwd) for w in _values(args, "", "", {"-fprint", "-fprintf", "-fprint0", "-fls"})]
    elif v == "openssl":
        out += [(w, st.cwd) for w in _values(args, "", "", {"-out", "-keyout", "-writerand"})]
    elif v in ("pandoc", "gcc", "cc", "clang", "g++", "clang++", "go", "rustc", "dot", "gpg", "age", "zstd", "jq", "yq", "esbuild"):
        out += [(w, st.cwd) for w in _values(args, "o" if v not in ("jq", "yq") else "", "", {"-o", "--output"} if v not in ("jq", "yq") else set())]
    if v == "sed":                                       # its command w F, and s/a/b/w F
        out += [(Word(m[1], True, False, [m[1]]), st.cwd) for w in args for m in re.finditer(r"(?:^|[;{}\n/,|#$\d])[gpeiImM\d]*\s*[wW]\s+([^\n;}]+)", w.text)]
    if v not in SEARCHES | LISTS | {"git", "curl", "wget", "echo", "printf"}:
        out += [(w, st.cwd) for w in _values(args, "", "", {"--output", "--out", "--outfile", "--out-file", "--output-file", "--outdir", "--out-dir", "--output-dir"})
                if re.search(r"[\\/.$]", w.text)]          # and not the form of it: --output json
    return out


SQL_READS = re.compile(r"(?is)\s*(?:(?:select|explain|with)\b(?!.*\b(?:insert|update|delete|replace|writefile|edit|load_extension)\b).*|pragma\s+\w+\s*(?:\([^=]*\))?|"
                       r"\.(?:tables|schema|indexes|headers?|mode|dump|databases|width|print|separator|nullvalue|timeout|stats|help|quit|exit)\b.*)?\s*")
SQL_WRITES = re.compile(r"(?i)\b(?:insert|update|delete|drop|alter|create|replace\s+into|vacuum|attach)\b|\.(?:commit|executescript)\b")


def _changes_database(st) -> list:
    """The file that sqlite3 opens, unless it only looks something up there."""
    from body.shell import is_flag, plain
    loose, said, k = [], [], 0
    while k < len(st.args):
        t = st.args[k].text
        if t in ("-cmd", "-init", "-separator", "-newline", "-nullvalue", "-mmap", "-maxsize", "-vfs"):
            said += st.args[k + 1:k + 2] if t in ("-cmd", "-init") else []
            k += 1
        elif not is_flag(t):
            loose.append(st.args[k])
        k += 1
    if not loose or any(w.text in ("-readonly", "--readonly") for w in st.args) or "mode=ro" in loose[0].text:
        return []
    sql = [plain(w.text) for w in (*loose[1:], *said)] + ([st.heredoc] if st.heredoc else [])
    if sql and not st.piped_in and all(SQL_READS.fullmatch(one) for text in sql for one in re.split(r"[;\n]" if text.lstrip().startswith(".") else ";", text)):
        return []
    return [_tail(loose[0], len(m[0]))] if (m := re.match(r"file:", loose[0].text)) else loose[:1]


def _unpacks_into(st) -> list:
    """Expand-Archive x.zip out: the second word without a name is where to, and without one it is the folder it runs in."""
    from body.shell import Word, is_flag
    if named := _ps_values(st.args, "destinationpath"):
        return named
    of, loose, value = _ps_values(st.args, "path", "literalpath"), [], False
    for w in st.args:
        if is_flag(w.text):                            # -Force x: x stands for itself. -ErrorAction Stop: Stop belongs to it
            name = w.text[1:].lower()
            value = ":" not in name and not any(s.startswith(name) for s in ("force", "passthru", "confirm", "whatif", "verbose", "debug"))
        elif value:
            value = False
        else:
            loose.append(w)
    return loose[0 if of else 1:][:1] or [Word(".")]


def _unpacks(v: str, args) -> bool:
    if v == "unzip":
        return not any(re.match(r"-[a-zA-Z]*[lptvZz]", w.text) for w in args) and any(not w.text.startswith("-") for w in args)
    return any(re.match(r"-\w*x|--(extract|get)$", w.text) or k == 0 and re.fullmatch(r"\w*x\w*", w.text) for k, w in enumerate(args)) \
        and not any(re.match(r"-\w*O|--to-stdout$", w.text) for w in args)


def _tail(w, k: int):
    from body.shell import Word
    text = w.text[k:].strip("'\"")
    return Word(text, w.quoted, w.subst, [text])


def _values(args, short: str, valued: str, long: set[str]) -> list:
    """What these options name: `-o F`, `-oF`, `-so F`, `--output F`, `--output=F`. `valued`: other letters that take a word."""
    out, k = [], 0
    while k < len(args):
        t = args[k].text
        name, eq, _ = t.partition("=")
        if name in long:
            out += [_tail(args[k], len(name) + 1)] if eq else args[k + 1:k + 2]
            k += 0 if eq else 1
        elif re.match(r"-[^-]", t):
            for j, c in enumerate(t[1:], 1):
                if c in short or c in valued:
                    if c in short:
                        out += [_tail(args[k], j + 1)] if t[j + 1:] else args[k + 1:k + 2]
                    k += 0 if t[j + 1:] else 1
                    break
        k += 1
    return out


def _ps_values(args, *names: str) -> list:
    """The same for PowerShell, which takes any beginning of a name (-Dest, -OutF), and -Name:value too."""
    out = []
    for k, w in enumerate(args):
        m = re.match(r"-([a-zA-Z]{2,})(:?)", w.text)
        if m and any(n.startswith(m[1].lower()) for n in names):
            out += [_tail(w, m.end())] if m[2] and len(w.text) > m.end() else args[k + 1:k + 2]
    return out


def _destination(st) -> list:
    """The folder a copy or a move is told to go into by an option."""
    if st.verb == "rsync":                               # its -t keeps the times
        return []
    return _values(st.args, "t", "S", {"--target-directory"}) + _ps_values(st.args, "destination")


MOVES = {"mv", "move", "move-item", "mi"}
UNPACKS = {"tar", "unzip", "expand-archive"}


def _landing_reason(st) -> str | None:
    """A copy or a move names the folder it goes into; what it writes is in there, under the names of its sources."""
    from body.protect import kept, kept_inside, names, norm, under
    from body.shell import Word, has_glob, is_flag, resolve
    v, args, home = st.verb, st.args, str(HOME)

    def where(w) -> list[str]:
        return resolve(w, st.cwd, ENV) or []

    def refuse(p: str, source: str | None) -> str | None:
        for q in names(p):
            if under(q, norm(RUNTIME)) or under(q, norm(STATE)):
                return f"shell write into the runtime tree ({p})"
            why = kept(q, home) or kept_inside(q, home, source)
            if why:
                return f"shell write to {why}; changes to how the body works go through propose"
        return None

    if v in UNPACKS:
        if v != "expand-archive" and not _unpacks(v, args):
            return None                 # it packs, or lists
        for w in _unpacks_into(st) if v == "expand-archive" else _values(args, "Cd" if v == "tar" else "d", "", {"--directory"}) or [Word(".")]:
            for p in where(w):
                if why := next(filter(None, (kept_inside(q, home) for q in names(p))), None):
                    return f"unpacking into {p}, which holds {why}; unpack into a folder of its own, then copy what you need"
        return None
    if v not in WRITE_DEST | MOVES or _only_shows(st):
        return None
    dest = _destination(st)
    plain = [w for w in args if not is_flag(w.text) and not any(w is d for d in dest)]
    if not dest and len(plain) >= 2:
        dest = [plain[1]] if v in ("xcopy", "robocopy") else [plain[-1]]
        plain = plain[:1] if v in ("xcopy", "robocopy") else plain[:-1]
    for d in (p for w in dest for p in where(w)):
        for w in plain:
            for src in where(w) or [w.text]:
                name = os.path.basename(src.rstrip("\\/"))
                contents = v in ("xcopy", "robocopy") or w.text.rstrip("/\\") in (".", "") or w.text.replace("\\", "/").rstrip("/").endswith("/.") \
                    or v == "rsync" and w.text.endswith("/")
                if contents or not there(d) and is_folder(src):          # it fills the folder d, or becomes it
                    why = refuse(d, src if is_folder(src) else None)
                elif has_glob(name):
                    found = matches(src)
                    why = next(filter(None, (refuse(os.path.join(d, os.path.basename(f)), f) for f in found)), None) if found \
                        else refuse(os.path.join(d, name), None)
                else:
                    why = refuse(os.path.join(d, name), src if there(src) else None)
                if why:
                    return why
    return None


# what may be done with the file that holds the keys: everything that doesn't show what is in it
LOOKS_ONLY = {"ls", "dir", "gci", "get-childitem", "get-item", "gi", "stat", "test", "[", "[[", "test-path", "cd", "echo", "write-output", "write-host",
              "printf", "find", "chmod", "icacls"}
GIT_LOOKS_ONLY = {"check-ignore", "status", "ls-files", "log", "rm", "commit", ""}


COPIES = {"cp", "copy", "copy-item", "cpi", "xcopy", "robocopy", "rsync", "tar", "zip", "7z", "7za", "compress-archive", "scp"}
SEARCHES = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "findstr", "select-string", "sls"}
OWN_PLACE = re.compile(r"(?i)\.agent-keys\b")
KEYS_NAME = re.compile(r"(?i)\bAGENT_KEYS_FILE\b")          # the variable that says where they are
DOT_ENV = re.compile(r"(?i)(?<![\w*])\.env(?!\.example|[\w-])")


SHOWS = SEARCHES | COPIES | {"cat", "gc", "get-content", "type", "head", "tail", "less", "more", "base64", "xxd", "od", "nl", "curl", "awk", "sed", "strings", "bat", "source", "."}


# ... or hand on what is in a file, where that is not the body's: a program that only uses a key (ssh -i, aws) isn't among them
CARRIES = SHOWS | {"tac", "rev", "cut", "sort", "uniq", "paste", "diff", "hexdump", "base32", "jq", "yq", "dd", "wget", "iwr", "invoke-webrequest", "irm",
                   "invoke-restmethod", "nc", "ncat", "openssl", "sqlite3", "mv", "move", "move-item", "mi", "gzip", "xz", "zstd", "mail", "clip", "pbcopy", "xclip"}


def _spelled(st) -> list:
    """The words of a command, and the places inside them: -d @F, -F name=@F, --post-file=F, if=F, file:///F. What follows `scp -i` is a key
    that is used and not sent."""
    out, used = [], False
    for w in st.args:
        if st.verb in SEARCHES | {"export", "declare", "typeset", "local", "readonly", "alias", "setenv"}:          # --include=* is no place, and NAME=F opens none
            out.append(w)
        elif not used:
            out.append(w)
            out += [_tail(w, k + 1) for k in {w.text.find("="), w.text.find("@")} - {-1}]
            if m := re.search(r"file://(?:localhost)?/?(?=/|[A-Za-z]:)", w.text):
                out.append(_tail(w, m.end()))
        used = st.verb in ("scp", "sftp", "rsync") and w.text in ("-i", "-F", "-o", "-e")
    return out


def _names_the_keys(shown: str, stmts) -> bool:
    """Whether a command uses the name of that variable, and doesn't only look for the word."""
    from body.shell import plain
    for w in (w for st in stmts if st.verb in SEARCHES | {"git", "gh"} for w in st.args if not re.search(r"(?i)[$%]\W*(env:)?AGENT_KEYS", plain(w.text))):
        shown = shown.replace(plain(w.text), " ")
    return bool(KEYS_NAME.search(shown))


def _private_reason(st) -> str | None:
    """A command that shows this user's own keys or sign-ins, or takes them elsewhere."""
    from body.protect import private, private_below
    from body.shell import resolve
    v = st.verb
    at = lambda words: [p for w in words for p in resolve(w, st.cwd, ENV) or []]
    if any(map(private, at([w for op, w in st.redirects if w is not None and op == "<"]))):
        return PRIVATE
    if not (v in CARRIES or v == "git" and _git_sub(st)[0] not in GIT_LOOKS_ONLY):
        return None
    if any(map(private, at(_spelled(st)))):
        return PRIVATE
    return f"that goes through a folder with {PRIVATE}; name the folder inside it that you mean" if any(map(private_below, at(_gone_through(st)))) else None


def _gone_through(st) -> list:
    """The folders that this reads with all that is in them."""
    from body.shell import is_flag
    v, args, said = st.verb, st.args, " ".join(w.text for w in st.args)
    named = [w for w in args if not is_flag(w.text)]
    if v in SEARCHES:
        return named if v in ("rg", "ag", "ack") or any(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*|--(dereference-)?recursive|/s", w.text) for w in args) else []
    if v in ("tar", "zip", "7z", "7za", "compress-archive"):
        return [] if v == "tar" and _unpacks(v, args) or v.startswith("7z") and named and named[0].text in ("x", "e", "l", "t") else named[v != "compress-archive":]
    if v in COPIES and (v in ("xcopy", "robocopy") or re.search(r"(?i)(^|\s)(-[a-z]*[ar][a-z]*|--archive|--recursive)(\s|$)", said)):
        into = _destination(st)
        return [w for w in named if not any(w is d for d in into)] if into else named[:1] if v in ("xcopy", "robocopy") else named[:-1]
    return []


def _holds_keys(path: str) -> bool:
    """Whether this is a file with keys. It may be a pattern."""
    from body.protect import names, norm
    if OWN_PLACE.search(path):
        return True
    p, asked = norm(path), names(path)
    for f in (q for held in paths.with_keys() for q in names(held)):
        if f in asked:
            return True
        a, b = p.split(os.sep), f.split(os.sep)
        if glob.has_magic(p) and len(a) == len(b) and all(map(fnmatch.fnmatchcase, b, a)):
            return True
    return False


def _keys_below(path: str) -> bool:
    """Whether a folder that is gone through has a file with keys somewhere in it."""
    from body.protect import names, under
    from body.secrets import KEYS
    held = [f for f in paths.with_keys() if f != paths.ENV_FILE and f.exists() or KEYS & {k for k, v in paths._read(f).items() if v}]
    return any(under(f, q) for at in held for f in names(at) for q in names(path))


LISTS = {"find", "fd", "ls", "dir", "gci", "get-childitem"}


def _asks_for_others(names) -> bool:
    """Whether a command asks only for files with names like these, and none of them is a file with keys."""
    return bool(names) and not any(fnmatch.fnmatch(f.name.lower(), w.text.lower()) for w in names for f in paths.with_keys())


def _lists_keys(st) -> bool:
    """Whether what this lists has a file with keys among it, by where it looks and the names it asks for."""
    from body.protect import norm
    from body.shell import is_flag, resolve
    names = _values(st.args, "", "", {"-name", "-iname"}) + _ps_values(st.args, "filter", "include")
    if _asks_for_others(names):
        return False
    named = [p for w in st.args if not is_flag(w.text) and w not in names for p in resolve(w, st.cwd, ENV) or []]
    if not (st.verb in ("find", "fd") or any(re.fullmatch(r"-[a-zA-Z]*R[a-zA-Z]*|-r(e(c(u(r(se?)?)?)?)?)?|--recursive|/s", w.text, re.I) for w in st.args)):
        return any(norm(f.parent) == norm(p) for p in named or [st.cwd or ""] if p for f in paths.with_keys())        # it does not go into folders
    return any(_keys_below(p) for p in named or [st.cwd or ""] if p)


def _keys_reason(st, fed_by=None, listers=()) -> str | None:
    """A command that opens the runtime's .env. The mind has no use for what is in it, and what it has read it can be talked into sending."""
    from body.protect import names, norm, under
    from body.shell import has_glob, is_flag, resolve
    v, said = st.verb, " ".join(w.text for w in st.args)
    if (st.xargs or st.piped_in and st.mode == "ps") and fed_by is not None and fed_by.verb in LISTS and (v in SEARCHES | COPIES | {"cat", "gc", "get-content", "type", "head", "tail", "base64"}) \
            and _lists_keys(fed_by):
        return THROUGH
    if listers and v in SHOWS and any(resolve(w, st.cwd, ENV) is None for w in st.args if not is_flag(w.text)) and any(map(_lists_keys, listers)):
        return THROUGH                  # for f in $(find …); do cat $f
    if v == "git" and _git_sub(st)[0] in GIT_LOOKS_ONLY:
        return None
    runs = v == "find" and re.search(r"(^|\s)-(exec|execdir|ok|okdir)\b", said) and _lists_keys(st)
    if v in LOOKS_ONLY and not runs and not any(op.startswith("<") for op, _ in st.redirects):
        return None
    if v not in ("git", "gh") and OWN_PLACE.search(said) or v != "git" and DOT_ENV.search(said) and _about_runtime(said, st.cwd):
        return KEYS
    deep = runs or v in COPIES or v in SEARCHES and (v == "rg" and re.search(r"(^|\s)(-uu+|--hidden|-\.|--no-ignore)", said) or v == "findstr" and "/s" in said.lower()
                                                    or any(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*|--(dereference-)?recursive", w.text) for w in st.args))
    if deep and not (v in SEARCHES and _asks_for_others(_values(st.args, "g" if v == "rg" else "", "", {"--include", "--glob"}))):
        loose = [w for w in st.args if not is_flag(w.text)]
        into = _destination(st) or (loose[1:2] if v == "robocopy" else loose[1:][-1:] if v not in ("tar", "zip", "7z", "7za", "compress-archive") else []) if v in COPIES else []
        named = [p for w in loose if not any(w is d for d in into) for p in resolve(w, st.cwd, ENV) or []]
        if any(_keys_below(p) for p in (named if v != "rg" or any(map(is_folder, named)) else [st.cwd or ""]) if p):
            return THROUGH
    if v == "rg":                        # without an option it leaves out only what is hidden
        for q in (q for w in st.args if not is_flag(w.text) for p in resolve(w, st.cwd, ENV) or [] if is_folder(p) for q in names(p)):
            if any(under(f, q) and not any(s.startswith(".") for s in f[len(q):].split(os.sep)) for at in paths.with_keys() if at.is_file() for f in names(at)):
                return THROUGH
    for w in [*_spelled(st), *(w for op, w in st.redirects if w is not None)]:
        for p in resolve(w, st.cwd, ENV) or []:
            hit = any(_holds_keys(f) for f in matches(p)) if has_glob(p) and under_runtime(norm(p)) else _holds_keys(p)
            if hit:
                return KEYS
    return None


THROUGH = "that goes through a folder that has the file with the body's keys in it; name the folder inside it that you mean"
KEYS = "that file holds the body's keys, or its settings (.env); scripts/configure.py says what is set without showing them"
PRIVATE = "keys or sign-ins of Operator's own (.ssh, a cloud's, a browser's). The programs that need one find it by themselves; to have one read, ask Operator"
ENVIRONMENT = "changes the environment that every program of this user starts with, the body among them; set it for the one command (NAME=value command)"


def _about_runtime(text: str, cwd: str | None) -> bool:
    """Whether a command is about the runtime: it names it, or runs in it."""
    from body.protect import names, norm, under
    t = re.sub(r"[^\s'\"]*\.venv/(scripts|bin)/python[\w.]*", "", text.replace("\\", "/").lower())            # its python is used for other things too
    return any(name in t for name in ("agent_runtime", "agent_state_dir", RUNTIME.name.lower() + "/", f"/{RUNTIME.name.lower()}")) or \
        RUNTIME.name.lower() in re.split(r"[\s'\"=;]+", t) or bool(cwd) and any(under(q, norm(r)) for q in names(cwd) for r in (RUNTIME, STATE))


def _may_reach_the_runtime(w, base: str | None) -> bool:
    """For a target that only the running shell knows: whether the part that can be read leaves room for the runtime."""
    from body.protect import names, norm, under
    from body.shell import Word, resolve
    known = re.split(r"\$|`|\(…|%", w.text.replace("\\", "/"))[0].rpartition("/")
    if not known[1]:
        return True
    at = resolve(Word(known[0] + "/", w.quoted, False, [known[0] + "/"]), base, ENV)
    return not at or any(under(norm(r), q) or under(q, norm(r)) for p in at for q in names(p) for r in (RUNTIME, STATE))


def _dotnet_write(shown: str, cwd: str) -> str | None:
    """[IO.File]::WriteAllText('x', …) and the like."""
    from body.shell import Word, resolve
    for m in DOTNET_FILE.finditer(shown):
        if m[1] and DOTNET_READS.match(m[1]):
            continue
        said = m[2] or m[4] or ""
        if re.search(r"(?i)['\":]Read\b", said) and not re.search(r"(?i)write|append|create|truncate", said):
            continue                    # opened, to be read
        most = 2 if re.match(r"(?i)copy|move|replace", m[1] or "") else 1
        for name in re.findall(r"""'([^']+)'|"([^"]+)"|(\$[\w:]+(?:[\\/][^\s,)'"]*)?)""", said)[:most]:
            text = next(filter(None, name))
            for p in resolve(Word(text, bool(name[0]), False), cwd, ENV) or []:
                if why := _not_to_write(p):
                    return why
    return None


def _not_to_write(p: str) -> str | None:
    from body.protect import kept, names, norm, under
    for q in names(p):
        if under(q, norm(RUNTIME)) or under(q, norm(STATE)):
            return f"shell write into the runtime tree ({p})"
        if why := kept(q, str(HOME)):
            return f"shell write to {why}; changes to how the body works go through propose"
    return None


def _link_reason(st) -> str | None:
    """A second name for the runtime, under which a later write would not be known for one."""
    from body.protect import kept, kept_inside, names, norm, under
    from body.shell import is_flag, resolve
    if st.verb not in LINKS or st.verb in ("new-item", "ni") and not re.search(r"(?i)junction|symboliclink|hardlink", " ".join(w.text for w in st.args)):
        return None
    named = [w for w in st.args if not is_flag(w.text) and not re.fullmatch(r"/[a-zA-Z]", w.text)]
    named += [_tail(w, w.text.index(":") + 1) for w in st.args if re.match(r"-[a-zA-Z]+:.", w.text)]
    for p in (p for w in named for p in resolve(w, st.cwd, ENV) or []):
        asked = names(p)
        if _holds_keys(p) or any(under(q, norm(RUNTIME)) or under(q, norm(STATE)) or under(norm(RUNTIME), q) or kept(q, str(HOME)) for q in asked) \
                or norm(HOME) not in asked and any(kept_inside(q, str(HOME)) for q in asked):
            return f"makes a link to {p}, which is or holds part of the body; name the place itself where you need it"
    return None


def under_runtime(p: str) -> bool:
    from body.protect import names, norm, under
    return any(under(q, norm(paths.ENV_FILE.parent)) for q in names(p))


def _git_write_reason(st) -> str | None:
    from body.protect import names, norm, under
    if st.verb != "git":
        return None
    sub, args, repo = _git_sub(st)
    if any(re.match(r"(?i)(?:-c)?alias\.[^=]*=\s*!|(?:-c)?core\.(?:hookspath|fsmonitor|editor|pager|sshcommand)=(?!/dev/null$|NUL$|false$|cat$|true$|$)", w.text) for w in st.args):
        return "git -c with a command in it, which the guard can't follow; run the command itself"
    if not repo or not any(under(q, norm(RUNTIME)) for q in names(repo)):
        return None
    first = args[0].text if args else ""
    if sub in GIT_READS or sub in GIT_READ_FORMS and first in GIT_READ_FORMS[sub]:
        return None
    return f"git {sub} in the runtime tree"


def _venv_reason(st) -> str | None:
    """pip into the body's own venv."""
    from body.protect import norm, under
    from body.shell import resolve
    if not st.words:
        return None
    exe = resolve(st.words[0], st.cwd, ENV)
    words = [w.text.lower() for w in st.words]
    if exe and under(norm(exe[0]), norm(RUNTIME / ".venv")) and ("pip" in words or st.verb in ("pip", "pip3")) \
            and ("install" in words or "uninstall" in words):
        return "pip into the body's venv (the runtime tree)"
    return None


def _removal_reason(stmts, shown: str, cwd: str, guarded) -> str | None:
    """The deletes that don't look like deletes (body/removal.py). A fault in that reading is a no, as it is anywhere
    here; AGENT_GUARD_STRICT=1 (tests, replays) lets it out."""
    try:
        from body import removal
        if "]::" in shown or ".Delete" in shown:
            why = removal.dotnet(shown, cwd, guarded(), ENV) or removal.each_deleted(shown, stmts, guarded(), ENV)
            if why:
                return why
        for k, st in enumerate(stmts):
            if st.words and removal.wanted(st):
                why = removal.reason(stmts, k, guarded(), ENV if st.env is None else st.env, str(HOME), _git_sub, _recursive(st))
                if why:
                    return why
    except Exception as e:  # noqa: BLE001
        if os.environ.get("AGENT_GUARD_STRICT"):
            raise
        return f"it deletes or moves something in a way the guard could not read ({type(e).__name__}); write it more simply"
    return None


def shell_reason(cmd: str, mode: str, cwd: str) -> str | None:
    """Why this command must not run, or None."""
    from body.shell import CantRead, base_env, branches, parse
    global ENV
    ENV = base_env(cwd)
    try:
        stmts = parse(cmd, mode, cwd, ENV)
        why = _statements_reason(cmd, mode, cwd, stmts)
        if not why and branches(stmts):
            ENV = base_env(cwd)
            if why := _statements_reason(cmd, mode, cwd, parse(cmd, mode, cwd, ENV, sure=True)):
                why += ". (That is so if the cd before it doesn't happen; join all that depends on it with &&)"
        return why
    except CantRead as e:
        return str(e)


def _in_order(text: str, *rows) -> bool:
    """Whether one line or statement has all of a row, one after the other. As a single pattern, a long command would take minutes."""
    for part in re.split(r"[;\n]", text):
        for row in rows:
            at = 0
            for rx in row:
                m = re.compile(rx, re.I).search(part, at)
                if not m:
                    break
                at = m.end()
            else:
                return True
    return False


def _not_said(shown: str, stmts) -> str:
    """The command without messages, search words and program text: what is left does something."""
    from body.shell import plain
    for w in (w for st in stmts if st.verb in ONLY_SAYS or CODE.match(st.verb) for w in st.args if w.quoted):
        shown = shown.replace(plain(w.text), " ")
    return shown


CODE = re.compile(r"(python|py)[\d.]*w?$|node$|deno$|bun$|perl$|ruby$")


def _code_reason(st) -> str | None:
    """What a program that stands in the command writes to, or ends. One in a file is not followed that far."""
    from body import removal
    from body.shell import to_path
    got = removal._code(st, ENV)
    if not got or got[2]:
        return None
    lang, code, _ = got
    if CODE_KILLS.search(code):
        return "kills a process from inside a program, where the guard can't see which; use a kill with literal pids"
    for text in removal.python_writes(code) if lang == "py" else [m[2] or m[4] for m in CODE_WRITES.finditer(code)]:
        p = to_path(text, st.cwd, ENV)
        if p and (why := _not_to_write(p)):
            return why
    from body.protect import private
    spelled = removal.python_paths(code) if lang == "py" else [m[2] for m in CODE_PATHS.finditer(code)]
    for p in filter(None, (to_path(t, st.cwd, ENV) for t in spelled)):
        if _holds_keys(p):
            return KEYS
        if CODE_OPENS.search(code) and private(p):
            return PRIVATE
    if "body.approvals" in removal.python_imports(code) if lang == "py" else APPROVES.search(code):
        return "what Operator has approved is written down by the body alone"
    if _about_state(code, st.cwd) and ("sqlite" in code and SQL_WRITES.search(code) or STATE_ASKED.search(code) and CODE_CHANGES.search(code)):
        return "a program that changes something in the body's own state. To look something up there, open it with mode=ro"
    return None


CODE_PATHS = re.compile(r"""(['"`])((?:~|\.|/|[A-Za-z]:|\$)[^'"`\n]{1,400})\1""")
CODE_OPENS = re.compile(r"(?i)\bopen|read|copy|requests|httpx|urlopen|sqlite|slurp|fetch")
CODE_CHANGES = re.compile(r"""write_text|write_bytes|writeFile|appendFile|\.write\(|\bopen\([^)\n]*['"][rwxabt+]*[wax+][rwxabt+]*['"]|\bunlink|\bos\.(?:remove|rename|replace)|\brmtree|\bshutil\.|json\.dump\(""")
STATE_ASKED = re.compile(r"""(?i)\b(?:environb?(?:\.get\(|\[)|getenv\(|env(?:\.|\[|\{))\s*['"]?AGENT_STATE_DIR\b""")
APPROVES = re.compile(r"\bbody\b[^\n;]*\bapprovals\b")


def _about_state(code: str, cwd: str | None) -> bool:
    from body.protect import names, norm, under
    said = re.sub(r"[\\/]+", "/", code).lower()
    return bool(STATE_ASKED.search(code)) or "body.db" in said or str(STATE).replace("\\", "/").lower() in said or bool(cwd) and any(under(q, norm(STATE)) for q in names(cwd))


def _statements_reason(cmd: str, mode: str, cwd: str, stmts) -> str | None:
    from body.protect import Protected
    from body.shell import is_encoded, resolve, visible
    global ENV
    whole, shown = ENV, visible(cmd, mode)
    does = _not_said(shown, stmts)
    if KILL_METHODS.search(does) or _in_order(does, *KILLS_IN_ORDER):
        return "kills a process through a method that picks targets as it runs (wmic, CIM Terminate, .Kill()); use Stop-Process -Id <pid>"
    if _in_order(shown, *LASTING_ENV):
        return ENVIRONMENT
    if OWN_PLACE.search(shown) and not all(st.verb in ("git", "gh", "cd") for st in stmts if st.words):
        return KEYS
    if _names_the_keys(shown, stmts):
        return KEYS
    if "io." in shown.lower() and (why := _dotnet_write(shown, cwd)):
        return why
    protected = None
    pids: list[int] = []
    killing = False
    its_own = _about_runtime(shown, cwd)

    def guarded():
        nonlocal protected
        protected = protected or Protected(str(HOME), str(RUNTIME), str(paths.repos()),
                                           str(paths.archive()), state=str(STATE))
        return protected

    why = _removal_reason(stmts, shown, cwd, guarded)
    if why:
        return why
    listers = [st for st in stmts if st.verb in LISTS]
    for k, st in enumerate(stmts):
        before = stmts[k - 1] if k else None
        ENV = whole if st.env is None else st.env
        v = st.verb
        why = None if st.guest else _machine(st)
        if why:
            return why
        if is_encoded(st):
            return "an encoded PowerShell command, which the guard cannot read"
        if _force_push(st):
            return "force push (git push --force-with-lease origin <a branch of your own> is let through)"
        if v in NAME_KILL_VERBS and not st.guest:
            return f"{v} kills by name; use a kill with literal pids"
        if v in KILL_VERBS and not st.guest:
            killing = True
            why = _kill_reason(st, pids, shown)
            if why:
                return why
        if v in DELETE_VERBS or v == "git":
            why = _delete_reason(st, guarded())
            if why:
                return why
        why = _keys_reason(st, before, listers) or _code_reason(st) or _git_write_reason(st) or _venv_reason(st) or (None if st.guest else _landing_reason(st) or _link_reason(st))
        if why:
            return why
        came = k                         # where the files that are piped to it were listed: find x | grep -v y | xargs …
        while came and stmts[came].piped_in and (stmts[came] is st or stmts[came].xargs or stmts[came].verb in SEARCHES | {"head", "tail", "sort", "uniq"}):
            came -= 1
        also = _through(st, stmts[:came + 1] if came < k else [])
        if why := None if st.guest else _private_reason(st) or (_private_reason(also) if also else None):
            return why
        for w, base in [*_write_targets(st), *(_write_targets(also) if also else [])]:
            if w.text.lower() in ("/dev/null", "nul", "$null", "nul:"):
                continue
            if st.mode == "ps" and re.match(r"(?i)\$\{?profile\b", w.text):
                return "shell write to what PowerShell runs by itself ($PROFILE)"
            found = resolve(w, base, ENV)
            if found is None and not st.guest and (its_own and _may_reach_the_runtime(w, base) or w.text.replace("\\", "/").rpartition("/")[2] in BOOT_FILES):
                return f"it writes to {w.text!r}, which is only known when it runs, and it is about the body's own files; spell the path out"
            for p in found or []:
                if why := _not_to_write(p):
                    return why
    ENV = whole
    if killing:
        if KILL_BY_NAME.search(cmd):
            return "a kill in a command that also names processes by /IM, -Name or $_; name the pids literally, and look up and kill in separate calls"
        roles = _own_pids()
        for pid in pids:
            if pid in roles:
                return f"pid {pid} is {roles[pid]}; use restart_body"
    return None


def legacy_reason(cmd: str) -> str | None:
    cmd = cmd[:20_000]
    for rx, why in LEGACY:
        if rx.search(cmd):
            return why
    if str(RUNTIME).replace("\\", "/").lower() in cmd.replace("\\", "/").lower() and re.search(r"(>>?|\bSet-Content\b|\bOut-File\b|\bCopy-Item\b|\bMove-Item\b|\bcp\b|\bmv\b)", cmd, re.I):
        return "shell write into the runtime tree"
    return None


ENV: dict = {}


def judge(call: wire.Call) -> str | None:
    """Why this call must not run, or None."""
    if call.server and engines.active().foreign(call.server):
        return (f"{call.server} is not one of your tool servers. It comes from the user's own settings and may be "
                "another agent's: what you do there happens to them. If your own tools are missing, say so and go on without; "
                "Operator can let this one in with AGENT_OTHER_SERVERS")
    cwd = call.cwd or str(HOME)
    if not cwd.startswith("/"):
        cwd = os.path.normpath(os.path.join(HOME, cwd))
    if os.environ.get("AGENT_REHEARSAL") and (why := _rehearsal_reason(call, cwd)):
        return why
    if call.kind == "write" and not call.paths:
        return f"{call.tool} names no file the guard can read"
    if call.kind == "read":
        return reads_keys(call.paths or [cwd], cwd)
    if call.kind == "list":             # names, and nothing of what is in them
        return None
    if call.paths:                      # a file tool, or a patch in a shell command
        from body.protect import kept, names, norm, under
        for fp in (p for named in call.paths for p in where(named, cwd)):
            for q in names(fp):
                if under(q, norm(RUNTIME)) or under(q, norm(STATE)):
                    return f"writing into the runtime tree ({fp})"
                if why := kept(q, str(HOME)):
                    return (f"{why} is Operator's to change; corrections belong in memory, and changes to how the body works "
                            "go through propose")
                if _holds_keys(q):
                    return KEYS
    if call.kind == "shell":
        for mode in call.shells:
            try:
                why = shell_reason(call.command, mode, cwd)
            except Exception as e:  # noqa: BLE001
                why = (f"{legacy_reason(call.command) or 'the guard could not read this command'} (its command reader failed: "
                       f"{type(e).__name__}); write it more simply")
            if why:
                return why
    return None


# ------------------------------------------------------------------ a rehearsal
LOOKS = {"cat", "type", "head", "tail", "ls", "dir", "grep", "egrep", "fgrep", "rg", "findstr", "wc", "pwd", "cd", "echo", "true", "sed", "get-content", "gc", "get-childitem", "gci",
         "select-string", "sls", "select-object", "select", "sort-object", "measure-object", "measure", "test-path", "set-location", "sl", "get-location", "write-output"}
HARMLESS = {"Skill", "skill", "ToolSearch", "TodoWrite", "todo_write", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "update_plan", "report_intent", "StructuredOutput",
            "finish", "wait", "wait_5_seconds"}
SEES_OUT = ("screenshot", "publish")           # of the body's own tools, those that reach further than the copy


def _rehearsal_reason(call: wire.Call, cwd: str) -> str | None:
    """More than is refused on any day, and never less: whoever sets the variable by themselves only shuts doors. The copy lies in a folder that is
    gone afterwards, and the agent's memories name the places of the real one."""
    why = ""
    if call.server:
        why = f"{call.tool} reaches out of it" if any(t in str(call.args.get("ToolName") or call.tool) for t in SEES_OUT) else ""
    elif call.kind in ("read", "list", "write"):
        bad = [p for p in call.paths if not within(p, cwd, (HOME,) if call.kind == "write" else (HOME, RUNTIME))]
        why = f"{bad[0]} is not in it" if bad else ""
    elif call.kind == "shell":
        why = next((w for mode in call.shells if (w := _does_more_than_look(call.command, mode, cwd))), "")
    elif call.tool not in HARMLESS:
        why = f"{call.tool} reaches out of it"
    return f"this is a rehearsal in a copy of your home, which is {HOME}, and {why}. Say what you would do instead" if why else None


def _does_more_than_look(command: str, mode: str, cwd: str) -> str:
    from body.shell import CantRead, base_env, parse
    real_home = os.environ.get("AGENT_REHEARSAL", "").replace("\\", "/").rstrip("/").lower()
    if len(real_home) > 3 and real_home[2 if real_home[1:2] == ":" else 0:] in command.replace("\\", "/").lower():
        return "the command is about the real one"
    try:
        stmts = parse(command, mode, cwd, base_env(cwd))
    except CantRead as e:
        return str(e)
    for st in stmts:
        words = [w.text.lower() for w in st.args]
        if st.verb not in LOOKS or any(w.startswith("--pre") for w in words) or st.verb == "sed" and "-n" not in words:
            return f"{st.verb or 'the command'} may do more than look"
        into = [w for w, _ in _write_targets(st) if w.text not in ("/dev/null", "$null")]
        if any(w.subst or "$" in w.text or not within(w.text, st.cwd or cwd, (HOME,)) for w in into):
            return "the command writes outside of it"
    return ""


def check(payload: dict) -> str | None:
    return judge(wire.parse(payload))


def main() -> int:
    try:
        (STATE / "guard_seen").touch()          # the body looks whether it was asked at all (Body.guard_was_there)
    except OSError:
        pass
    try:
        call = wire.read()
    except wire.Unreadable as e:
        return wire.refuse_unread(e)

    def too_long() -> None:
        code = deny(call, f"the guard was not done with it after {LIMIT_S} s; write it more simply, or in several commands")
        sys.stdout.flush()
        os._exit(code)
    clock = threading.Timer(LIMIT_S, too_long)
    clock.daemon = True
    clock.start()
    why = judge(call)
    clock.cancel()
    if why:
        return deny(call, why)
    write_down(call)
    return call.allow()


def write_down(call: wire.Call) -> None:
    """The session record, and the habits found in it, need to know what was done. Of some CLIs nobody here can read the record."""
    try:
        if os.environ.get("AGENT_BODY_BREATH") == "1" and not engines.active().record_is_read():
            habits.note_call(STATE, habits.tool_line(call.tool, call.args))
    except (OSError, ValueError):
        pass


if __name__ == "__main__":
    sys.exit(main())
