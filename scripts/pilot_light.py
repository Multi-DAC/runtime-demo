"""The pilot light: every five minutes the system runs this, and it starts the body again when it is dead or hung.

A body that is dead is started. One that lives but whose heartbeat is old is hung: it is ended, and started. Never a second
one: the lock is looked at first, and the body refuses to run twice. When the body's service is off, that is somebody's
wish and nothing is done."""
from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
STALE_MIN = 15
AGAIN_S = 75               # a body beats twice a minute


def look(state_dir: Path, say, service=None, end=None, wait_s: float = 5, again_s: float = AGAIN_S) -> str:
    """What was done: "", "started" or "ended". A computer that has just woken finds a heartbeat as old as its sleep was long, in a
    body that is well. So an old one is looked at a second time, once a living body has had the time to beat."""
    from body import procs
    if service is None:
        from body import service
    now = service.state(service.BODY)
    if now in ("missing", "off", "unknown"):
        return ""
    pid = procs.lock_holder(state_dir)
    if pid:
        if _age_min(state_dir) <= STALE_MIN:
            return ""
        time.sleep(again_s)
        if (age := _age_min(state_dir)) <= STALE_MIN or procs.lock_holder(state_dir) != pid:
            return ""
        say(f"HUNG: pid {pid} lives, but its heartbeat is {age:.0f} min old; it is ended")
        (end or _end)(pid)
        time.sleep(wait_s)
        if service.state(service.BODY) != "running":          # else scripts/start.py sees it end, and starts it again
            service.start()
        return "ended"
    if now == "running":
        return ""                                             # scripts/start.py is there, between two starts
    say(f"the runtime is dead (it was pid {procs.locked_by(state_dir)[0] or 'none'}); it is started")
    service.start()
    return "started"


def _age_min(state_dir: Path) -> float:
    try:
        return (time.time() - (state_dir / "heartbeat.json").stat().st_mtime) / 60
    except OSError:
        return 0


def _end(pid: int) -> None:
    os.kill(pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)       # on Windows the first is as final as the second


def main() -> int:
    from body import paths
    paths.load_env()
    state_dir = paths.state()
    state_dir.mkdir(parents=True, exist_ok=True)
    log = state_dir / "pilot_light.log"

    def say(text: str) -> None:
        with log.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    try:
        look(state_dir, say)
        return 0
    except Exception as e:  # noqa: BLE001 — there is nobody to see it but the log
        say(f"the watchdog failed: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
