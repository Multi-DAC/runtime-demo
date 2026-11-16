"""Process tree helpers (Windows, ctypes only). Used by the guard and by body_status to know
which processes are 'you': the body, the current breath's claude.exe, and the tool server."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import os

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


def breath_pid() -> int | None:
    """The nearest claude.exe above us: the breath this tool server or hook belongs to."""
    for pid, exe in ancestors()[1:]:
        if exe.lower() == "claude.exe":
            return pid
    return None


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
