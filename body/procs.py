"""Process tree helpers (Windows, ctypes only). Used by the guard and by body_status to know
which processes are 'you': the body, the CLI that runs the current breath, and the tool server."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import json
import os
import signal

TH32CS_SNAPPROCESS = 0x00000002


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)), ("th32ModuleID", w.DWORD),
        ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", w.DWORD), ("szExeFile", ctypes.c_wchar * 260),
    ]


def snapshot() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, exe name) for every process."""
    k32 = ctypes.windll.kernel32
    h = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    out: dict[int, tuple[int, str]] = {}
    if h == -1 or h == 0:
        return out
    try:
        e = _PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if k32.Process32FirstW(h, ctypes.byref(e)):
            while True:
                out[int(e.th32ProcessID)] = (int(e.th32ParentProcessID), e.szExeFile)
                if not k32.Process32NextW(h, ctypes.byref(e)):
                    break
    finally:
        k32.CloseHandle(h)
    return out


def ancestors(pid: int | None = None, limit: int = 20) -> list[tuple[int, str]]:
    """[(pid, exe), ...] from this process upward, parents first after self."""
    snap = snapshot()
    pid = pid or os.getpid()
    chain: list[tuple[int, str]] = []
    seen: set[int] = set()
    while pid and pid not in seen and len(chain) < limit and pid in snap:
        seen.add(pid)
        ppid, exe = snap[pid]
        chain.append((pid, exe))
        pid = ppid
    return chain


def breaths() -> set[str]:
    """The executables that run a breath on this body, in lower case."""
    from . import engines, paths
    names = {n.lower() for n in engines.active().processes}
    own = os.path.basename(paths.get("AGENT_PROGRAM")).lower()
    return names | ({own if own.endswith(".exe") else own + ".exe"} if own else set())


def recorded() -> int | None:
    """The process the body wrote down as its breath (Engine.started), if it still runs. The standalone engine's is a
    python like many others, so its name says nothing."""
    from . import paths
    try:
        row = json.loads((paths.state() / "child.json").read_text(encoding="utf-8"))
        return row["pid"] if row["born"] and created(row["pid"]) == row["born"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def breath_pid() -> int | None:
    """The nearest process above us that is a breath: the one this tool server or hook belongs to."""
    names, own = breaths(), recorded()
    for pid, exe in ancestors()[1:]:
        if pid == own or exe.lower() in names:
            return pid
    return None


def end_orphan(state_dir) -> str:
    """At the body's start: if the last body died in the middle of a breath, its CLI may still be running, in the session
    this body is about to resume, with nobody to hear it. Two at once would spoil the session, so it is ended. Only the
    process that was written down, and only if it is the same one: Windows hands pids out again."""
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


def alive(pid: int) -> bool:
    return pid in snapshot()


def created(pid: int) -> int | None:
    """When a process started (a FILETIME), so a pid Windows hands out again is not mistaken for it."""
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        k32.CloseHandle(h)


def running(pid: int, born: int | None = None) -> bool:
    """Is this process still running, and (given `born`, from created()) still the same process?"""
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code = w.DWORD()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:   # STILL_ACTIVE
            return False
    finally:
        k32.CloseHandle(h)
    return born is None or created(pid) == born


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("PageFaultCount", w.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t),
    ]


def committed(pid: int) -> int | None:
    """Bytes of memory a process has committed (its private bytes: what it has asked for, in RAM or paged
    out), or None where Windows will not say. Committed, not resident: 80 GB on a 32 GB machine is mostly
    in the page file, and that is the case worth an alarm."""
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        c = _PROCESS_MEMORY_COUNTERS_EX()
        c.cb = ctypes.sizeof(c)
        if not k32.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb):
            return None
        return int(c.PrivateUsage)
    finally:
        k32.CloseHandle(h)


def heavy(limit: int) -> list[tuple[int, str, int, int | None]]:
    """(pid, exe, committed bytes, created) for every process at or over `limit` bytes, largest first."""
    out = []
    for pid, (_, exe) in snapshot().items():
        n = committed(pid)
        if n is not None and n >= limit:
            out.append((pid, exe, n, created(pid)))
    return sorted(out, key=lambda r: -r[2])
