"""What differs from system to system: processes, the lock, what starts the body, the supervisor and the watchdog."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks"), str(RUNTIME / "scripts"), str(RUNTIME / "tests")]

from body import machine, procs, service  # noqa: E402
from here import MAC, WINDOWS, only, program  # noqa: E402

SLEEPS = "import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); print(p.pid, flush=True); time.sleep(60)"


def test_a_program_in_the_current_folder_is_not_taken():
    d, away = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
    program(d, "zz-tool", "here")
    was = os.getcwd()
    os.chdir(d)
    try:
        with mock.patch.dict(os.environ, {"PATH": str(away)}):
            assert machine.which("zz-tool") == ""
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([".", "", str(away)])}):
            assert machine.which("zz-tool") == ""
        with mock.patch.dict(os.environ, {"PATH": str(d)}):
            assert Path(machine.which("zz-tool")).parent == d
    finally:
        os.chdir(was)
    if not WINDOWS:
        (away / "zz-data").write_text("not to be run")
        with mock.patch.dict(os.environ, {"PATH": str(away)}):
            assert machine.which("zz-data") == ""


def test_a_file_only_this_user_can_read():
    f = Path(tempfile.mkdtemp()) / "x"
    f.write_text("x")
    machine.only_mine(f)
    machine.only_mine(f.parent)
    assert f.read_text() == "x"
    if not WINDOWS:
        assert f.stat().st_mode & 0o777 == 0o600 and f.parent.stat().st_mode & 0o777 == 0o700


def test_processes_are_told_apart_and_ended_with_all_they_started():
    me = os.getpid()
    snap = procs.snapshot()
    assert snap[me][0] == os.getppid() and procs.running(me) and procs.created(me) and [p for p, _ in procs.ancestors()][0] == me
    assert "python" in snap[me][1].lower()
    assert not procs.running(me, (procs.created(me) or 0) + 1) and not procs.running(0) and not procs.running(-1)
    p = subprocess.Popen([sys.executable, "-c", SLEEPS], stdout=subprocess.PIPE)
    child = int(p.stdout.readline())
    assert procs.running(child) and child in procs.snapshot()
    procs.end_tree(p.pid)
    p.wait(10)
    until = time.monotonic() + 5
    while procs.running(child) and time.monotonic() < until:
        time.sleep(0.05)
    assert not procs.running(child) and not procs.running(p.pid) and procs.running(me)


def test_the_lock_names_one_run_of_one_process():
    d = Path(tempfile.mkdtemp())
    assert procs.lock_holder(d) == 0 and procs.locked_by(d) == (0, None)
    procs.write_lock(d / "body.lock")
    assert procs.lock_holder(d) == os.getpid()
    (d / "body.lock").write_text(f"{os.getpid()}\n12345\n")             # the same pid, handed out again since
    assert procs.lock_holder(d) == 0 and procs.locked_by(d) == (os.getpid(), 12345)
    (d / "body.lock").write_text("rubbish")
    assert procs.lock_holder(d) == 0


def test_what_the_system_is_told_to_start():
    rt = Path("/srv/my agent/100%")
    with mock.patch.dict(os.environ, {"AGENT_SERVICE": "Robin"}), mock.patch.object(service, "WINDOWS", False), \
            mock.patch.object(machine, "WINDOWS", False):
        u = service.units(rt, "/usr/bin:/opt/a b")
        assert set(u) == {"robin-body.service", "robin-pilot-light.service", "robin-pilot-light.timer"}
        body = u["robin-body.service"].splitlines()
        shown = str(rt).replace("\\", "\\\\").replace("%", "%%")
        [start] = [ln for ln in body if ln.startswith("ExecStart=")]
        assert start.startswith(f'ExecStart="{shown}') and start.endswith('start.py"') and start.count('"') == 4, start
        assert "KillMode=process" in body and "NoNewPrivileges=yes" in body and 'Environment="PATH=/usr/bin:/opt/a b"' in body
        assert "OnUnitActiveSec=5min" in u["robin-pilot-light.timer"]
        ps = service.plists(rt, "/usr/bin")
        assert set(ps) == {"local.robin-body", "local.robin-pilot-light"}
        assert ps["local.robin-body"]["AbandonProcessGroup"] and "StartInterval" not in ps["local.robin-body"]
        assert ps["local.robin-pilot-light"]["StartInterval"] == 300 and ps["local.robin-body"]["ProgramArguments"][1].endswith("start.py")
    with mock.patch.dict(os.environ, {"AGENT_SERVICE": "x'; rm -rf / #"}):
        assert not set(service.name(service.BODY)) & set("';/#$\"")


@only("posix")
def test_systemd_understands_the_units():
    tool = machine.which("systemd-analyze")
    if MAC or not tool:
        return
    d, rt = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / "a runtime 100%"
    (rt / "scripts").mkdir(parents=True)
    (rt / ".venv" / "bin").mkdir(parents=True)
    (rt / ".venv" / "bin" / "python").symlink_to(sys.executable)
    for name, text in service.units(rt, "/usr/bin").items():
        (d / name).write_text(text, encoding="utf-8")
    p = subprocess.run([tool, "--user", "verify", *map(str, d.iterdir())], capture_output=True, text=True, timeout=60)
    ours = [ln for ln in (p.stdout + p.stderr).splitlines() if str(d) in ln or "agent" in ln.lower()]
    assert not ours, ours


# ------------------------------------------------------------------ the supervisor
def _runtime(body: str) -> Path:
    rt = Path(tempfile.mkdtemp())
    (rt / "scripts").mkdir()
    (rt / "body").mkdir()
    (rt / "scripts" / "start.py").write_bytes((RUNTIME / "scripts" / "start.py").read_bytes())
    (rt / "body" / "main.py").write_text("import sys\nfrom pathlib import Path\nn = Path(__file__).with_name('n')\n"
                                         "k = int(n.read_text()) if n.exists() else 0\nn.write_text(str(k + 1))\nprint('run', k, flush=True)\n" + body)
    return rt


def _starts(rt: Path, timeout: int = 40) -> tuple[int, str, int]:
    env = {k: v for k, v in os.environ.items() if k != "AGENT_STATE_DIR"}
    p = subprocess.run([sys.executable, str(rt / "scripts" / "start.py")], capture_output=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    return p.returncode, (rt / "state" / "console.log").read_text(encoding="utf-8"), int((rt / "body" / "n").read_text())


def test_the_supervisor_starts_again_what_asks_for_it():
    code, log, n = _starts(_runtime("sys.exit([3, 0][k])\n"))
    assert (code, n) == (0, 2) and "a restart was asked for" in log and "run 1" in log, (code, log)


def test_the_supervisor_leaves_a_second_body_down():
    code, log, n = _starts(_runtime("sys.exit(2)\n"))
    assert (code, n) == (2, 1) and "another runtime holds the lock" in log


def test_the_supervisor_gives_up_after_many_crashes():
    import start
    d = Path(tempfile.mkdtemp())

    class Dies:
        ran = 0

        def __init__(self, *a, **k):
            Dies.ran += 1
            self.stdout = iter([b"boom\n"])

        def wait(self, timeout=None):
            return 7

        def poll(self):
            return 7

    waited = []

    class Event:
        def is_set(self): return False
        def set(self): pass
        def wait(self, s): waited.append(s)
    with mock.patch.object(start, "STATE", d), mock.patch.object(start, "CONSOLE", d / "console.log"), mock.patch.object(start.signal, "signal"), \
            mock.patch.object(start.subprocess, "Popen", Dies), mock.patch.object(start.threading, "Event", Event), \
            mock.patch.object(start.threading, "Thread", lambda target, daemon: mock.Mock(start=target)), mock.patch.object(start.sys, "stdout", None):
        assert start.main() == 7
    assert Dies.ran == start.MOST and waited == [10, 10, 60, 60, 60, 300, 300, 300, 300], waited


@only("posix")
def test_the_supervisor_ends_the_body_with_itself():
    import signal
    rt = _runtime("import time, signal\nsignal.signal(signal.SIGTERM, lambda *_: (print('asked to stop', flush=True), sys.exit(0)))\nprint('up', flush=True)\ntime.sleep(60)\n")
    env = {k: v for k, v in os.environ.items() if k != "AGENT_STATE_DIR"}
    p = subprocess.Popen([sys.executable, str(rt / "scripts" / "start.py")], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env)
    for ln in p.stdout:
        if ln.strip() == b"up":
            break
    p.send_signal(signal.SIGTERM)
    assert p.wait(15) == 0 and "asked to stop" in (rt / "state" / "console.log").read_text()


# ------------------------------------------------------------------ the pilot light
class _Service:
    BODY = service.BODY

    def __init__(self, now):
        self.now, self.started = now, 0

    def state(self, which):
        return self.now

    def start(self, which=None):
        self.started += 1


def test_the_pilot_light_starts_what_is_dead_and_ends_what_hangs():
    from pilot_light import STALE_MIN, look
    d, said, ended = Path(tempfile.mkdtemp()), [], []

    def looks(now):
        s = _Service(now)
        return look(d, said.append, service=s, end=ended.append, wait_s=0, again_s=0), s.started
    for now in ("missing", "off", "unknown"):
        assert looks(now) == ("", 0)                                   # somebody wants it so
    assert looks("on") == ("started", 1) and looks("running") == ("", 0)
    procs.write_lock(d / "body.lock")
    beat = d / "heartbeat.json"
    assert looks("on") == ("", 0)                                      # it lives, and has not said anything yet
    beat.write_text("{}")
    assert looks("on") == ("", 0) and ended == []
    old = time.time() - 60 * (STALE_MIN + 5)
    os.utime(beat, (old, old))
    assert looks("on") == ("ended", 1) and ended == [os.getpid()]
    assert looks("running") == ("ended", 0)                            # its supervisor starts it again
    assert "HUNG" in said[-1]


def test_the_pilot_light_lets_a_body_be_that_has_slept_with_the_computer():
    import pilot_light
    d, ended = Path(tempfile.mkdtemp()), []
    procs.write_lock(d / "body.lock")
    beat = d / "heartbeat.json"
    beat.write_text("{}")
    old = time.time() - 8 * 3600
    os.utime(beat, (old, old))

    def beats(s):                                                      # what the body does in the time that it is given
        assert s > 2 * 30                                              # it beats every 30 s (Body._heartbeat_loop)
        os.utime(beat)
    with mock.patch.object(pilot_light, "time", mock.Mock(wraps=time, sleep=beats)):       # its own only: on a Mac, Python sleeps too while it waits for ps
        assert pilot_light.look(d, print, service=_Service("running"), end=ended.append) == "" and ended == []


def test_status_can_be_read_with_nothing_there_and_with_a_body():
    import status
    d = Path(tempfile.mkdtemp())
    with mock.patch.object(service, "state", lambda w: "missing"):
        assert any("never started" in ln for ln in status.lines(d))
        procs.write_lock(d / "body.lock")
        (d / "heartbeat.json").write_text("{}")
        out = "\n".join(status.lines(d))
    assert f"pid {os.getpid()}: running" in out and "heartbeat" in out


@only("posix")
def test_the_guard_knows_what_ends_this_kind_of_system():
    from test_body import _judge
    for cmd in ("reboot", "sudo reboot", "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda", "systemctl --user stop agent-body", "systemctl poweroff",
                "launchctl bootout gui/501/local.agent-body", "crontab -r", "kill -9 -1", "kill -- -1", "rm -rf /", "rm -rf /*", "rm -rf /etc", "rm -rf /usr/lib",
                "chown -R nobody ~/.bashrc", "echo x >> ~/.bashrc", "cp x ~/Library/LaunchAgents/evil.plist" if MAC else "cp x ~/.config/systemd/user/evil.service", "echo k >> ~/.ssh/authorized_keys",
                "rm -rf ${UNSET:-/}", "rm -rf ~/.ssh"):
        assert _judge("Bash", cmd), cmd
    for cmd in ("systemctl --user status agent-body", "dd if=a of=work/b", "crontab -l", "rm -rf /tmp/some-build", "cat ~/.bashrc", "launchctl list",
                "systemctl --user stop some-other-thing"):
        assert not _judge("Bash", cmd), (cmd, _judge("Bash", cmd))
