"""The MCP server's side of dense search: a worker process (dense_worker.py) and a stand-in for embed.Dense.

Nothing here imports numpy or torch, so the server process loads no new DLL (see dense_worker.py for why). start()
runs before mcp.run(): it spawns the worker, puts it in a kill-on-close job (so it dies with this process however
this process ends, even mid-load or hung), and starts the two threads that write requests and read answers, so
neither a process nor a thread is created while the stdio transport runs. The worker inherits no handle of ours.

A search waits up to READY_WAIT_S for the worker to finish loading. One unanswered request (ANSWER_WAIT_S) marks the
worker failed and kills it; a failed worker makes every later search lexical at once. Whenever a search that could
have been hybrid is lexical, `lexical` says why, and search_memory prints it in its header: never silently lexical.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from memory_mcp import embed

READY_WAIT_S = 45.0     # a cold load can take ~30 s of imports alone
ANSWER_WAIT_S = 30.0    # one rank is ~25 ms on the GPU, ~100 ms on the CPU; the request write counts too


def _kill_on_close_job(proc: subprocess.Popen):
    """A Windows job object holding `proc`, killed when the last handle to the job closes: ours, at our exit."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW")
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):   # ExtendedLimitInformation
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
    if not k32.AssignProcessToJobObject(job, int(proc._handle)):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")
    return job                                               # never closed by us: the OS closes it when we exit


def _with_its_parent():
    """The same on Linux: the system ends the worker when we end. A Mac has nothing like it; there the worker looks for
    itself (dense_worker.py)."""
    if not sys.platform.startswith("linux"):
        return None
    import ctypes
    import signal
    prctl = ctypes.CDLL(None, use_errno=True).prctl          # looked up here: between fork and exec there is little one may do
    return lambda: prctl(1, signal.SIGKILL, 0, 0, 0)         # PR_SET_PDEATHSIG


class Client:
    def __init__(self, index_dir: Path, db: Path, log: Path | None = None, worker: Path | None = None):
        self.index_dir = index_dir
        self.no_rerank = False
        self.lexical: str | None = None          # why the last search was lexical when it could have been hybrid
        env = dict(os.environ, HF_HUB_OFFLINE="1", PYTHONIOENCODING="utf-8", HF_HUB_DISABLE_PROGRESS_BARS="1",
                   TRANSFORMERS_VERBOSITY="error", TQDM_DISABLE="1")
        args = [sys.executable, str(worker or Path(__file__).with_name("dense_worker.py")), str(index_dir), str(db)]
        if log:
            args.append(str(log))              # the worker opens it itself, in append mode, one line per event
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     env=env, close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                     preexec_fn=_with_its_parent())
        try:
            self._job = _kill_on_close_job(self.proc)
        except OSError as e:
            self._job = None
            print(f"dense: no kill-on-close job for the worker ({e!r}); it still exits on EOF", file=sys.stderr)
        self.ready = threading.Event()
        self.failed: str | None = None
        self._answers: dict[int, dict] = {}
        self._cv = threading.Condition()
        self._next = 0
        self._out: queue.Queue = queue.Queue()
        self._lock = threading.Lock()            # one request in flight: sync tools run inline, but be sure
        threading.Thread(target=self._read, name="dense-reader", daemon=True).start()
        threading.Thread(target=self._write, name="dense-writer", daemon=True).start()

    def _fail(self, why: str) -> None:
        if self.failed is None:
            self.failed = why
            print(f"dense: worker failed, search is lexical from now on: {why}", file=sys.stderr)
        try:
            self.proc.kill()
        except OSError:
            pass
        self.ready.set()
        with self._cv:
            self._cv.notify_all()

    def _read(self) -> None:
        try:
            for raw in self.proc.stdout:
                try:
                    msg = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "ready" in msg:
                    if msg["ready"]:
                        print(f"dense: worker ready in {msg.get('load_s')} s on {msg.get('device')}", file=sys.stderr)
                        self.ready.set()
                    else:
                        self._fail(f"worker could not load: {msg.get('error')}")
                    continue
                with self._cv:
                    self._answers[msg.get("id")] = msg
                    self._cv.notify_all()
        except Exception as e:  # noqa: BLE001
            self._fail(f"reader stopped: {e!r}")
            return
        try:
            code = self.proc.wait(5)
        except subprocess.TimeoutExpired:
            code = None
        self._fail(f"worker exited ({code})")

    def _write(self) -> None:
        while True:
            data = self._out.get()
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (OSError, ValueError) as e:
                self._fail(f"request not delivered: {e!r}")

    def get(self, index_dir: Path, stamp: str | None, model: str):
        """A stand-in for embed.get: None (lexical) unless the worker is up and this build has vectors."""
        self.lexical = None
        if Path(index_dir) != self.index_dir or model != embed.MODEL:
            return None
        have = embed.read_stamp(index_dir, model)
        if not stamp or have != stamp:
            self.lexical = ("no dense vectors are built" if not have else
                            "the dense vectors are for another index build (a refresh may be running)")
            return None
        if not self.ready.wait(READY_WAIT_S):
            self.lexical = f"the dense worker was still loading after {READY_WAIT_S:.0f} s"
            return None
        if self.failed:
            self.lexical = f"the dense worker failed ({self.failed})"
            return None
        return Remote(self, stamp)

    def rank(self, stamp: str, query: str, depth: int, allowed, exclude) -> list[int]:
        try:
            msg = self._ask({"stamp": stamp, "query": query, "depth": depth,
                             "allowed": sorted(allowed) if allowed is not None else None,
                             "exclude": sorted(exclude) if exclude else None}, ANSWER_WAIT_S)
            if msg["ids"] is None:
                raise RuntimeError(msg.get("why") or "no vectors for this build")
            return msg["ids"]
        except Exception as e:  # noqa: BLE001
            self.lexical = f"dense ranking failed ({e})"
            raise

    def _ask(self, req: dict, wait_s: float) -> dict:
        with self._lock:
            if self.failed:
                raise RuntimeError(self.failed)
            self._next += 1
            rid = self._next
            self._out.put((json.dumps({"id": rid, **req}) + "\n").encode("utf-8"))
            deadline = time.monotonic() + wait_s
            with self._cv:
                while rid not in self._answers and self.failed is None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self._cv.wait(left)
                msg = self._answers.pop(rid, None)
            if msg is None:
                if self.failed is None:
                    self._fail(f"no answer in {wait_s:.0f} s")
                raise RuntimeError(self.failed)
        if "error" in msg:
            raise RuntimeError(f"dense worker: {msg['error']}")
        return msg


class Remote:
    """What index._fuse needs of embed.Dense: encode() then rank(). The query is encoded in the worker."""

    def __init__(self, client: Client, stamp: str):
        self.client, self.stamp = client, stamp

    def encode(self, query: str) -> str:
        return query

    def rank(self, q: str, depth: int, allowed: set[int] | None = None, exclude: set[int] | None = None) -> list[int]:
        return self.client.rank(self.stamp, q, depth, allowed, exclude)

    def rerank(self, query: str, texts: list[str]) -> list[float] | None:
        """None: this computer doesn't, and isn't asked again."""
        if self.client.no_rerank:
            return None
        scores = self.client._ask({"rerank": query, "texts": texts}, READY_WAIT_S)["scores"]      # the first one loads the model
        self.client.no_rerank = scores is None
        return scores


class Lexical:
    """Installed when the worker cannot start, so embed.get never falls back to loading torch in this process."""

    def __init__(self, why: str):
        self.lexical = why

    def get(self, index_dir: Path, stamp: str | None, model: str):
        return None


def start(index_dir: Path, db: Path, log: Path | None = None, worker: Path | None = None) -> Client | Lexical:
    try:
        return Client(index_dir, db, log, worker)
    except Exception as e:  # noqa: BLE001
        print(f"dense: worker failed to start, search stays lexical: {e!r}", file=sys.stderr)
        return Lexical(f"the dense worker could not start ({e!r})")
