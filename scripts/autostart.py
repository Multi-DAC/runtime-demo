"""Let the system start the agent when you sign in, and look every five minutes whether it still runs.

    python scripts/autostart.py install     both, switched off
    python scripts/autostart.py on          both on (installs them first if need be), and the body started now
    python scripts/autostart.py off         both off; a body that runs goes on until you stop it
    python scripts/autostart.py remove      both taken out again
    python scripts/autostart.py             how it stands"""
from __future__ import annotations

import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import paths, service  # noqa: E402


def main(argv: list[str]) -> int:
    paths.load_env()
    what = argv[0] if argv else "show"
    if what not in ("install", "on", "off", "remove", "show"):
        print(__doc__)
        return 2
    try:
        if what in ("install", "on"):
            for made in service.install(RUNTIME, enable=what == "on"):
                print(f"written  {made}")
        if what == "on" and service.state(service.BODY) != "running":
            service.start()
        if what == "off":
            service.turn(False)
        if what == "remove":
            service.remove()
    except service.ServiceError as e:
        print(f"FAILED   {e}")
        return 1
    for one in (service.BODY, service.PILOT):
        print(f"{service.name(one)}: {service.state(one)}")
    if what != "remove":
        for h in service.hints():
            print(f"HINT     {h}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main(sys.argv[1:]))
