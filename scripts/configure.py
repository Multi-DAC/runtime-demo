"""Set this body up for the engine in .env, or say what is missing.   python scripts/configure.py [--check]

Writes what the CLI reads about this body (its guard, its hooks, its tools), with this machine's paths in it. The body
does the same at every start and before every breath, so this is for looking at it first. With --check nothing is written."""
import shutil
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import engines  # noqa: E402
from body.config import load  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = load()
    e, bad = engines.find(cfg.engine)(cfg), []
    print(f"engine   {e.name} ({e.cli}); run against the real program: {e.can.checked or 'NEVER, see body/engines/' + e.name + '.py'}")
    print(f"minds    {cfg.self_model or 'its own choice'}, then {cfg.fallback_model or 'no other'}; clerks {cfg.housekeeping_model or 'its own choice'}")
    print(f"home     {cfg.home}")
    if e.program and not (shutil.which(e.exe) or Path(e.exe).is_file()):
        bad.append(f"{e.exe} is not here: install {e.cli}, or set AGENT_PROGRAM to where it is")
    if not cfg.home.is_dir():
        bad.append(f"the home {cfg.home} does not exist: make it, or set AGENT_HOME")
    elif trouble := e.boot_trouble():
        bad.append(trouble)
    if not Path(cfg.python_bin).is_file():
        bad.append(f"{cfg.python_bin} is not here: py -3.12 -m venv .venv, then .venv\\Scripts\\pip install -r requirements.txt")
    if not (cfg.telegram_token and cfg.telegram_chat_id):
        print("telegram not set in .env: the body can act, but not hear or speak")
    if cfg.home.is_dir():
        wrote = [] if "--check" in sys.argv else e.install()
        for p in e.files():
            print(f"{'written ' if str(p) in wrote else 'as it is' if p.is_file() else 'MISSING '} {p}")
    lacks = {"hears": "a message to a running breath waits until it ends", "says_compacted": "a compaction is inferred from the context's size",
             "names_sessions": "the CLI names the sessions", "guards": "NO GUARD: no tool call is checked"}
    for what, instead in lacks.items():
        if not getattr(e.can, what):
            print(f"without  {what}: {instead}")
    if shut := [s for s in e.users_servers() if e.foreign(s)]:
        print(f"refused  tools of {', '.join(shut)}: {e.cli} gives them to every session of this Windows user (AGENT_OTHER_SERVERS lets them in)")
    for b in bad:
        print(f"TO DO    {b}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
