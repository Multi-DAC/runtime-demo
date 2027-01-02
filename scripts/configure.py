"""Set this runtime up for the engine in .env, or say what is missing.   python scripts/configure.py [--check]

Writes what the CLI reads about this runtime (its guard, its hooks, its tools), with this machine's paths in it. The runtime
does the same at every start and before every run, so this is for looking at it first. With --check nothing is written."""
import os
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import channels, engines, paths, skills  # noqa: E402
from body.config import load  # noqa: E402
from body.machine import WINDOWS  # noqa: E402
from body.secrets import KEYS  # noqa: E402
from body.sync import open_to_all  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = load()
    e, bad = engines.find(cfg.engine)(cfg), []
    print(f"engine   {e.name} ({e.cli}); run against the real program: {e.can.checked or 'NEVER, see body/engines/' + e.name + '.py'}")
    print(f"models   {cfg.self_model or 'its own choice'}, then {cfg.fallback_model or 'no other'}; background jobs {cfg.housekeeping_model or 'its own choice'}")
    print(f"home     {cfg.home}")
    bad += e.todo()
    if not cfg.home.is_dir():
        bad.append(f"the home {cfg.home} does not exist: make it, or set AGENT_HOME")
    if not Path(cfg.python_bin).is_file():
        bad.append(f"{cfg.python_bin} is not here: run {'setup.cmd' if WINDOWS else 'sh setup.sh'}")
    for name, have in cfg.channels.items():
        kind = channels.find(name)
        print(f"channel  {kind.label}" + ("" if kind.approves else "; a yes to a change in the runtime doesn't count there"))
        bad += [f"{kind.label} lacks {k}" for k in kind.missing(have)]
    if not cfg.channels:
        print("channel  none: the agent can act, but not hear or speak")
    elif not any(channels.find(n).approves for n in cfg.channels):
        print("without  a channel where a yes counts: a proposal can't be approved")
    if held := sorted(KEYS & {k for k, v in paths._read(paths.ENV_FILE).items() if v}):
        print(f"open     {', '.join(held)} in {paths.ENV_FILE}, where the agent may read and search: the setup moves keys to a place of their own")
    if loose := sorted(k for k in KEYS if os.environ.get(k) and k not in os.environ.get("AGENT_FROM_ENV_FILE", "").split(",") and not paths.from_file().get(k)):
        print(f"open     {', '.join(loose)} in your user's environment: every program you start is given it, the agent's among them. The setup keeps keys in a file instead")
    if not WINDOWS and cfg.home.is_dir() and cfg.home.stat().st_mode & 0o077:
        print(f"open     other users of this computer can look into {cfg.home}: chmod 700 closes it")
    if cfg.home.is_dir() and (at := open_to_all(cfg.home)):
        bad.append(f"anyone can read {at}, where the home would be pushed: make it private")
    if cfg.home.is_dir():
        wrote = [] if "--check" in sys.argv else e.install()
        if "--check" not in sys.argv:
            came = skills.gather(cfg.home, e)
            skills.folder(cfg.home, e).mkdir(parents=True, exist_ok=True)        # a folder that is not there when a session opens may not be watched
            print(f"skills   {len(skills.live(cfg.home))} in {skills.folder(cfg.home, e)}" + (f"; brought over from another engine's: {', '.join(came)}" if came else ""))
        # only now: the file that this CLI reads may be one of those just written, and point to AGENTS.md
        if (trouble := e.boot_trouble()) and not ("--check" in sys.argv and cfg.home / e.boot_file in e.files()):
            bad.append(trouble)
        for p in e.files():
            print(f"{'written ' if str(p) in wrote else 'as it is' if p.is_file() else 'MISSING '} {p}")
    lacks = {"hears": "a message that comes during a run waits until it ends", "says_compacted": "a compaction is inferred from the context's size",
             "names_sessions": "the CLI names the sessions", "guards": "NO GUARD: no tool call is checked"}
    if e.name == "stub":
        print("This engine gives canned answers. It has no model that could call a tool, so there is no guard either; scripts/setup.py gives it a model")
    for what, instead in lacks.items():
        if not getattr(e.can, what) and e.name != "stub":
            print(f"without  {what}: {instead}")
    if shut := [s for s in e.users_servers() if e.foreign(s)]:
        print(f"refused  tools of {', '.join(shut)}: {e.cli} gives them to every session of this user (AGENT_OTHER_SERVERS lets them in)")
    for b in bad:
        print(f"TO DO    {b}")
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
