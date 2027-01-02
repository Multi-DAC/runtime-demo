"""What the system starts by itself: the body (scripts/start.py) when you sign in, and its pilot light
(scripts/pilot_light.py) every five minutes. Windows' Task Scheduler, systemd's user units on Linux, launchd on a Mac: all
of them run as you, and none needs an administrator.

Two agents on one machine need two names: AGENT_SERVICE in .env, "Agent" unless given."""
from __future__ import annotations

import os
import plistlib
import re
import subprocess
from pathlib import Path

from . import paths
from .machine import MAC, QUIET, WINDOWS, exe, which
from .secrets import keyless

EVERY_MIN = 5
BODY, PILOT = "body", "pilot light"


class ServiceError(Exception):
    pass


def name(which_one: str) -> str:
    """As the system knows it: "Agent body" for the Task Scheduler, agent-body for the others."""
    own = re.sub(r"[^A-Za-z0-9 _-]", "", paths.get("AGENT_SERVICE", "Agent")).strip() or "Agent"
    return f"{own} {which_one}" if WINDOWS else f"{own}-{which_one}".lower().replace(" ", "-")


def _run(*args: str, env: dict | None = None, timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                           env={**keyless(), **(env or {})}, **QUIET)
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)
    return p.returncode, (p.stdout + p.stderr).strip()


def _must(*args: str, **more) -> str:
    code, said = _run(*args, **more)
    if code:
        raise ServiceError(f"{' '.join(args[:3])} … failed ({code}): {said[-500:]}")
    return said


def command(which_one: str, runtime: Path) -> list[str]:
    from .machine import venv_python
    py = venv_python(runtime)
    if WINDOWS:                                          # the one without a console, so that no window opens
        py = py.with_name(exe("pythonw"))
    return [str(py), str(runtime / "scripts" / ("start.py" if which_one == BODY else "pilot_light.py"))]


# ------------------------------------------------------------------ Windows
_REGISTER = r"""
$ErrorActionPreference = 'Stop'
$act = @{ Execute = $env:A_EXE; Argument = '"' + $env:A_SCRIPT + '"'; WorkingDirectory = $env:A_DIR }
$set = @{ AllowStartIfOnBatteries = $true; DontStopIfGoingOnBatteries = $true; MultipleInstances = 'IgnoreNew' }
if ($env:A_EVERY) {
    $on = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes $env:A_EVERY)
    $set.ExecutionTimeLimit = New-TimeSpan -Minutes 2; $set.StartWhenAvailable = $true
} else {
    $on = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"; $on.Delay = 'PT1M'
    $set.ExecutionTimeLimit = [TimeSpan]::Zero
}
$task = New-ScheduledTask -Action (New-ScheduledTaskAction @act) -Trigger $on -Settings (New-ScheduledTaskSettingsSet @set) -Description $env:A_ABOUT
if ($env:A_ENABLE -ne '1') { $task.Settings.Enabled = $false }
Register-ScheduledTask -TaskName $env:A_NAME -InputObject $task -Force | Out-Null
"""


def _powershell(script: str, **env: str) -> str:
    shell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return _must(shell, "-NoProfile", "-NonInteractive", "-Command", script, env=env)


# ------------------------------------------------------------------ Linux
def _units() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"


def _quoted(s: str) -> str:
    """One word of a unit file: % and $ mean something there, and so do quotes."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def units(runtime: Path, path: str) -> dict[str, str]:
    """{file name: its text}. KillMode: what the agent has started to run on by itself must outlive the body.
    NoNewPrivileges: whatever is started here can't become root, sudo or not."""
    def service(which_one: str, about: str, *more: str) -> str:
        env = '"PATH=' + path.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'
        return "\n".join([
            "[Unit]", f"Description={about}", "", "[Service]", f"ExecStart={' '.join(map(_quoted, command(which_one, runtime)))}",
            f"WorkingDirectory={str(runtime).replace('%', '%%')}", f"Environment={env}", "KillMode=process", "NoNewPrivileges=yes", *more, ""])
    body, pilot = name(BODY), name(PILOT)
    return {
        f"{body}.service": service(BODY, "An agent's runtime", "TimeoutStopSec=60", "", "[Install]", "WantedBy=default.target"),
        f"{pilot}.service": service(PILOT, "Starts an agent's runtime again when it is dead or hung", "Type=oneshot"),
        f"{pilot}.timer": "\n".join(["[Unit]", f"Description=Every {EVERY_MIN} minutes: {pilot}", "", "[Timer]", "OnStartupSec=3min",
                                     f"OnUnitActiveSec={EVERY_MIN}min", "AccuracySec=30s", "", "[Install]", "WantedBy=timers.target", ""]),
    }


def _unit(which_one: str) -> str:
    return name(which_one) + (".service" if which_one == BODY else ".timer")


# ------------------------------------------------------------------ macOS
def _label(which_one: str) -> str:
    return "local." + name(which_one)


def _plist(which_one: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{_label(which_one)}.plist"


def _domain() -> str:
    return f"gui/{os.getuid()}"


def plists(runtime: Path, path: str) -> dict[str, dict]:
    """{label: what launchd is told}. AbandonProcessGroup: what the agent has started must outlive the body."""
    out = {}
    for which_one in (BODY, PILOT):
        log = str(runtime / "state" / "launchd.log")
        out[_label(which_one)] = {
            "Label": _label(which_one), "ProgramArguments": command(which_one, runtime), "WorkingDirectory": str(runtime),
            "EnvironmentVariables": {"PATH": path}, "RunAtLoad": True, "AbandonProcessGroup": True,
            "StandardOutPath": log, "StandardErrorPath": log, **({"StartInterval": EVERY_MIN * 60} if which_one == PILOT else {})}
    return out


# ------------------------------------------------------------------ the same words for all three
def state(which_one: str) -> str:
    """missing, off (there, but it will not start), on (it will), running, or unknown."""
    if WINDOWS:
        try:
            said = _powershell("$t = Get-ScheduledTask -TaskName $env:A_NAME -ErrorAction SilentlyContinue; if ($t) { [string]$t.State } else { 'Missing' }",
                               A_NAME=name(which_one))
        except ServiceError:
            return "unknown"
        return {"Missing": "missing", "Disabled": "off", "Running": "running"}.get(said.strip(), "on")
    if MAC:
        if not _plist(which_one).is_file():
            return "missing"
        code, said = _run("/bin/launchctl", "print", f"{_domain()}/{_label(which_one)}")
        if code:
            return "off"
        return "running" if re.search(r"^\s*state = running\s*$", said, re.M) else "on"
    code, said = _run("systemctl", "--user", "show", _unit(which_one), "-p", "LoadState,ActiveState,UnitFileState")
    if code:
        return "unknown"
    rows = dict(ln.split("=", 1) for ln in said.splitlines() if "=" in ln)
    if rows.get("LoadState") == "not-found":
        return "missing"
    if which_one == BODY and rows.get("ActiveState") in ("active", "activating", "deactivating"):
        return "running"
    return "on" if (rows.get("UnitFileState") or "").startswith("enabled") else "off"


def install(runtime: Path, enable: bool, path: str = "") -> list[str]:
    """Tell the system about both. Without `enable` they are there and off. Returns what was written."""
    path = path or os.environ.get("PATH", "")
    if WINDOWS:
        for which_one, about in ((BODY, "Starts an agent's runtime when you sign in (scripts/start.py). One at a time."),
                                 (PILOT, f"Every {EVERY_MIN} minutes: starts the agent's runtime again when it is dead or hung (scripts/pilot_light.py).")):
            program, script = command(which_one, runtime)
            _powershell(_REGISTER, A_NAME=name(which_one), A_EXE=program, A_SCRIPT=script, A_DIR=str(runtime), A_ABOUT=about,
                        A_EVERY=str(EVERY_MIN) if which_one == PILOT else "", A_ENABLE="1" if enable else "0")
        return [f"the scheduled task {name(w)}" for w in (BODY, PILOT)]
    if MAC:
        wrote = []
        (runtime / "state").mkdir(exist_ok=True)
        for which_one, (label, about) in zip((BODY, PILOT), plists(runtime, path).items()):
            p = _plist(which_one)
            p.parent.mkdir(parents=True, exist_ok=True)
            _run("/bin/launchctl", "bootout", f"{_domain()}/{label}")            # an older one, if it is loaded
            p.write_bytes(plistlib.dumps(about))
            wrote.append(str(p))
            _turn(which_one, enable)
        return wrote
    if not which("systemctl"):
        raise ServiceError("there is no systemd here; let whatever this system has run scripts/start.py when you sign in, and "
                           "scripts/pilot_light.py every five minutes")
    d = _units()
    d.mkdir(parents=True, exist_ok=True)
    for file, text in units(runtime, path).items():
        (d / file).write_text(text, encoding="utf-8")
    _must("systemctl", "--user", "daemon-reload")
    for which_one in (BODY, PILOT):
        _turn(which_one, enable)
    return [str(d / f) for f in units(runtime, path)]


def _turn(which_one: str, on: bool) -> None:
    if WINDOWS:
        _powershell(f"{'Enable' if on else 'Disable'}-ScheduledTask -TaskName $env:A_NAME | Out-Null", A_NAME=name(which_one))
    elif MAC:
        at = f"{_domain()}/{_label(which_one)}"
        # a plist in that folder is loaded at every sign-in unless it is also disabled
        _must("/bin/launchctl", "enable" if on else "disable", at)
        if on and _run("/bin/launchctl", "print", at)[0]:
            _must("/bin/launchctl", "bootstrap", _domain(), str(_plist(which_one)))
        elif not on:
            _run("/bin/launchctl", "bootout", at)
    else:
        _must("systemctl", "--user", "enable" if on else "disable", *(["--now"] if which_one == PILOT else []), _unit(which_one))


def turn(on: bool) -> None:
    """Both on or both off. Off leaves a body that runs alone: stop() ends it."""
    for which_one in (PILOT, BODY) if not on else (BODY, PILOT):
        _turn(which_one, on)


def start(which_one: str = BODY) -> None:
    if WINDOWS:
        _powershell("Start-ScheduledTask -TaskName $env:A_NAME", A_NAME=name(which_one))
    elif MAC:
        _must("/bin/launchctl", "kickstart", f"{_domain()}/{_label(which_one)}")
    else:
        _must("systemctl", "--user", "start", _unit(which_one))


def remove() -> None:
    """Take both out again."""
    if WINDOWS:
        for w in (PILOT, BODY):
            _powershell("Unregister-ScheduledTask -TaskName $env:A_NAME -Confirm:$false -ErrorAction SilentlyContinue", A_NAME=name(w))
        return
    for w in (PILOT, BODY):
        if state(w) != "missing":
            _turn(w, False)
    for p in ([_plist(w) for w in (BODY, PILOT)] if MAC else [_units() / f for f in units(Path("/"), "")]):
        p.unlink(missing_ok=True)
    if not MAC:
        _must("systemctl", "--user", "daemon-reload")


def hints() -> list[str]:
    """What the system would still like, in words for the person who can do it."""
    if WINDOWS or MAC:
        return []
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    code, said = _run("loginctl", "show-user", user, "-p", "Linger")
    return [] if code or "Linger=yes" in said else [
        f"to keep the agent running while you are not signed in: sudo loginctl enable-linger {user}"]
