"""What runs on this machine: which processes are "you" (the body, the CLI that runs the current breath, the tool server),
and whether one that was written down still lives. Windows by ctypes, Linux by /proc, macOS by ps."""
from __future__ import annotations

import json
import os
import signal
import subprocess
from collections.abc import Collection
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from .machine import LINUX, QUIET, WINDOWS, bare

if WINDOWS:
    import ctypes
    import ctypes.wintypes as w

    K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    K32.OpenProcess.restype = K32.CreateToolhelp32Snapshot.restype = w.HANDLE
    K32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    K32.CloseHandle.argtypes = [w.HANDLE]
    LIMITED = 0x1000                      # PROCESS_QUERY_LIMITED_INFORMATION
    STILL_ACTIVE = 259

    class _ENTRY(ctypes.Structure):       # PROCESSENTRY32W
        _fields_ = [
            ("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)), ("th32ModuleID", w.DWORD),
            ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", w.DWORD), ("szExeFile", ctypes.c_wchar * 260),
        ]

    class _MEMORY(ctypes.Structure):      # PROCESS_MEMORY_COUNTERS_EX
        _fields_ = [
            ("cb", w.DWORD), ("PageFaultCount", w.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t),
        ]

    K32.Process32FirstW.argtypes = K32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(_ENTRY)]
    K32.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    K32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    K32.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(_MEMORY), w.DWORD]

    def _opened(pid: int, read):
        """read(handle) for a process that can be opened, else None."""
        h = K32.OpenProcess(LIMITED, False, pid)
        if not h:
            return None
        try:
            return read(h)
        finally:
            K32.CloseHandle(h)

    def snapshot() -> dict[int, tuple[int, str]]:
        """pid -> (parent pid, program name) for every process."""
        out: dict[int, tuple[int, str]] = {}
        h = K32.CreateToolhelp32Snapshot(0x00000002, 0)       # TH32CS_SNAPPROCESS
        if not h or h == w.HANDLE(-1).value:
            return out
        try:
            e = _ENTRY()
            e.dwSize = ctypes.sizeof(_ENTRY)
            more = K32.Process32FirstW(h, ctypes.byref(e))
            while more:
                out[int(e.th32ProcessID)] = (int(e.th32ParentProcessID), e.szExeFile)
                more = K32.Process32NextW(h, ctypes.byref(e))
        finally:
            K32.CloseHandle(h)
        return out

    def created(pid: int) -> int | None:
        """When a process started, as a number that only grows. A pid is handed out again; the two together are not."""
        def read(h):
            times = [w.FILETIME() for _ in range(4)]
            if not K32.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
                return None
            return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return _opened(pid, read)

    def _runs(pid: int) -> bool:
        def read(h):
            code = w.DWORD()
            return bool(K32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == STILL_ACTIVE
        return bool(_opened(pid, read))

    def committed(pid: int) -> int | None:
        """Bytes of memory a process has asked for, in RAM or paged out, or None where the system will not say. Not what is
        resident: 80 GB on a 32 GB machine is mostly in the page file, and that is the case worth an alarm."""
        def read(h):
            c = _MEMORY()
            c.cb = ctypes.sizeof(c)
            return int(c.PrivateUsage) if K32.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb) else None
        return _opened(pid, read)

elif LINUX:
    @lru_cache(maxsize=1)
    def _boot() -> int:
        """A number for this run of the system: the clock of /proc starts from nothing at every boot, and so do the pids."""
        try:
            return int(Path("/proc/sys/kernel/random/boot_id").read_text().replace("-", "")[:5], 16)
        except (OSError, ValueError):
            return 0

    def _stat(pid) -> tuple[str, str, int, int] | None:
        """(name, state, parent, start) of a process."""
        try:
            text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            name, rest = text[text.index("(") + 1:text.rindex(")")], text[text.rindex(")") + 2:].split()
            return name, rest[0], int(rest[1]), int(rest[19])
        except (OSError, ValueError, IndexError):
            return None

    def snapshot() -> dict[int, tuple[int, str]]:
        """pid -> (parent pid, program name) for every process. One that has ended and waits to be noticed is not one."""
        rows = {int(d): _stat(d) for d in os.listdir("/proc") if d.isdigit()}
        return {pid: (r[2], r[0]) for pid, r in rows.items() if r and r[1] not in "ZX"}

    def created(pid: int) -> int | None:
        """When a process started, as a number that only grows. A pid is handed out again; the two together are not."""
        r = _stat(pid)
        return (_boot() << 42 | r[3]) if r else None

    def _runs(pid: int) -> bool:
        r = _stat(pid)
        return bool(r) and r[1] not in "ZX"

    def committed(pid: int) -> int | None:
        """Bytes of memory that are this process's alone, in RAM or swapped out, or None where the system will not say."""
        try:
            rows = dict(ln.split(":", 1) for ln in Path(f"/proc/{pid}/status").read_text(errors="replace").splitlines() if ":" in ln)
            return sum(int(rows[k].split()[0]) * 1024 for k in ("RssAnon", "VmSwap"))
        except (OSError, ValueError, KeyError, IndexError):
            return None

else:
    def _ps(*which: str) -> dict[int, tuple[int, str, int, int, str]]:
        """pid -> (parent, state, start, resident bytes, name)."""
        try:
            said = subprocess.run(["/bin/ps", *which, "-o", "pid=,ppid=,stat=,rss=,lstart=,comm="], capture_output=True, text=True,
                                  errors="replace", timeout=20, stdin=subprocess.DEVNULL, env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"}).stdout
        except (OSError, subprocess.TimeoutExpired):
            return {}
        out = {}
        for ln in said.splitlines():
            f = ln.split(None, 9)          # Thu Dec 31 06:48:00 2026 is five of them
            try:
                began = int(datetime.strptime(" ".join(f[4:9]), "%a %b %d %H:%M:%S %Y").timestamp())
                out[int(f[0])] = (int(f[1]), f[2], began, int(f[3]) * 1024, os.path.basename(f[9].strip()).lstrip("-"))
            except (ValueError, IndexError):
                continue
        return out

    def snapshot() -> dict[int, tuple[int, str]]:
        """pid -> (parent pid, program name) for every process. One that has ended and waits to be noticed is not one."""
        return {pid: (r[0], r[4]) for pid, r in _ps("-ax").items() if not r[1].startswith("Z")}

    def created(pid: int) -> int | None:
        """When a process started, as a number that only grows. A pid is handed out again; the two together are not."""
        r = _ps("-p", str(pid)).get(pid)
        return r[2] if r else None

    def _runs(pid: int) -> bool:
        r = _ps("-p", str(pid)).get(pid)
        return bool(r) and not r[1].startswith("Z")

    def committed(pid: int) -> int | None:
        """Bytes of memory a process has in RAM: all that ps will say here."""
        r = _ps("-p", str(pid)).get(pid)
        return r[3] if r else None


# ------------------------------------------------------------------ the same on every system
def running(pid: int, born: int | None = None) -> bool:
    """Is this process still running, and (given `born`, from created()) still the same process?"""
    return pid > 0 and _runs(pid) and (born is None or created(pid) == born)


def alive(pid: int) -> bool:
    return running(pid)


def ancestors(pid: int | None = None, limit: int = 20) -> list[tuple[int, str]]:
    """[(pid, program), ...] from this process upward, parents first after self."""
    snap = snapshot()
    pid = pid or os.getpid()
    chain: list[tuple[int, str]] = []
    seen: set[int] = set()
    while pid and pid not in seen and len(chain) < limit and pid in snap:
        seen.add(pid)
        ppid, name = snap[pid]
        chain.append((pid, name))
        pid = ppid
    return chain


def breaths() -> set[str]:
    """How the process of a breath can be called, without the .exe: any engine's own names, and that of AGENT_PROGRAM."""
    from . import engines, paths
    names = {n for e in engines.NAMES for n in engines.find(e).processes}
    own = os.path.basename(paths.get("AGENT_PROGRAM", "").replace("\\", os.sep))
    return names | ({bare(own)} if own else set())


def recorded() -> int | None:
    """The process the body wrote down as its breath (Engine.started), if it still runs. The standalone engine's is a
    python like many others, so its name says nothing."""
    from . import paths
    return noted(paths.state())


def noted(state_dir: Path) -> int | None:
    """The same in any state folder, such as that of a room (side.py) or of a sitting (exam.py)."""
    try:
        row = json.loads((state_dir / "child.json").read_text(encoding="utf-8"))
        return row["pid"] if row["born"] and created(row["pid"]) == row["born"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def breath_pid() -> int | None:
    """The nearest process above us that is a breath: the one this tool server or hook belongs to."""
    names, own = breaths(), recorded()
    for pid, name in ancestors()[1:]:
        if pid == own or bare(name) in names:
            return pid
    return None


def end_orphan(state_dir) -> str:
    """At the body's start: if the last body died in the middle of a breath, its CLI may still be running, in the session
    this body is about to resume, with nobody to hear it. Two at once would spoil the session, so it is ended. Only the
    process that was written down, and only if it is the same one: pids are handed out again."""
    note = state_dir / "child.json"
    try:
        row = json.loads(note.read_text(encoding="utf-8"))
        note.unlink()
        if row["born"] and created(row["pid"]) == row["born"]:
            os.kill(row["pid"], signal.SIGTERM)
            return f"the last body ended in the middle of a breath, whose process (pid {row['pid']}) still ran; it has been ended"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return ""


def end_tree(pid: int, spare: Collection[int] = ()) -> None:
    """End a process and everything it started, but for those in `spare` and what they started."""
    if WINDOWS and not spare:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, stdin=subprocess.DEVNULL, timeout=30, **QUIET)
        return
    def send(pids, what) -> None:
        for p in pids:
            try:
                os.kill(p, what)
            except OSError:
                pass

    def below(tree: list[int]) -> list[int]:
        new, all_ = [], snapshot()
        while more := [c for c, (parent, _) in all_.items() if (parent in tree or parent in new) and c not in (*tree, *new, *spare, os.getpid())]:
            new += more
        return new
    tree = [pid]
    if WINDOWS:                         # nothing can be held here. All of them are looked for first, since one that has ended no longer leads to those below it
        tree += below(tree)
        send(tree, signal.SIGTERM)
        send(below(tree), signal.SIGTERM)          # started meanwhile
        return
    send(tree, signal.SIGSTOP)
    while new := below(tree):           # held first, so that none can start another while the rest are looked for
        send(new, signal.SIGSTOP)
        tree += new
    send(tree, signal.SIGKILL)


def heavy(limit: int) -> list[tuple[int, str, int, int | None]]:
    """(pid, program, committed bytes, created) for every process at or over `limit` bytes, largest first."""
    out = []
    for pid, (_, name) in snapshot().items():
        n = committed(pid)
        if n is not None and n >= limit:
            out.append((pid, name, n, created(pid)))
    return sorted(out, key=lambda r: -r[2])


# ------------------------------------------------------------------ whose body it is
def write_lock(lock: Path) -> None:
    """This process is the body. When it began is written with it: after a restart of the machine its pid is another's."""
    lock.write_text(f"{os.getpid()}\n{created(os.getpid()) or ''}\n")


def lock_holder(state_dir: Path) -> int:
    """The pid of the body that runs, or 0."""
    pid, born = locked_by(state_dir)
    return pid if pid and running(pid, born) else 0


def locked_by(state_dir: Path) -> tuple[int, int | None]:
    """(pid, when it began) as the last body wrote them, whether or not it still runs. (0, None): no body has, or it said goodbye."""
    try:
        rows = (Path(state_dir) / "body.lock").read_text().split()
        return int(rows[0]), int(rows[1]) if len(rows) > 1 else None
    except (OSError, ValueError, IndexError):
        return 0, None
