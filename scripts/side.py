"""Side jobs and second looks (body/side.py): what runs, and how the last ones ended.

    python scripts/side.py              the list
    python scripts/side.py --stop ID    end one"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import paths, side  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--one"]:                           # the session in its room; side.keep starts it
        print(json.dumps(side.one(json.loads(sys.stdin.read()))))
        return 0
    paths.load_env()
    from body.config import load
    cfg = load()
    if sys.argv[1:2] == ["--keep"] and len(sys.argv) == 3:
        side.keep(cfg, sys.argv[2])
        return 0
    if sys.argv[1:2] == ["--stop"] and len(sys.argv) == 3:
        print("Ended." if side.stop(cfg.home, cfg.state_dir, sys.argv[2], "ended by hand") else f"{sys.argv[2]} does not run.")
        return 0
    if sys.argv[1:]:
        print(__doc__)
        return 2
    rows = side.rows(cfg.state_dir, old=True)[-20:]
    for r in rows:
        print(f"{r['id']}  {r['at'][:16].replace('T', ' ')}  {r['kind']:<4}  {r['state']:<7}  {r.get('tokens') or 0:>9,} tokens  {' '.join(r['task'].split())[:80]}")
    print("" if rows else "There have been none.")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
