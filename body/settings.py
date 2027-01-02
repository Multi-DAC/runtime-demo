"""What can be set, and how it is written down: the .env with the keys apart from it, the mind and the effort of the breaths.
The setup writes the first, the agent's own tools the second, and the page (body/channels/page.py) some of both."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from . import paths

RUNTIME = Path(__file__).resolve().parent.parent
EFFORTS = ("low", "medium", "high", "xhigh", "max")


class Unfit(ValueError):
    """Why it can't be set to that, for whoever wanted it."""


# ------------------------------------------------------------------ the .env
def with_settings(text: str, new: dict[str, str]) -> str:
    """The .env with these set, its comments and order kept. A setting that is commented out is switched on where it stands."""
    lines, left = text.replace("\r\n", "\n").rstrip("\n").split("\n") if text.strip() else [], dict(new)
    for off in (False, True):                       # one that is set comes before one that is only mentioned
        for k, ln in enumerate(lines):
            m = re.match(r"\s*#\s?([A-Z][A-Z0-9_]*)=" if off else r"\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=", ln)
            if m and m[1] in left:
                lines[k] = f"{m[1]}={_written(left.pop(m[1]))}"
    return "\n".join(lines + [f"{k}={_written(v)}" for k, v in left.items()]) + "\n"


def _written(v: str) -> str:
    if re.search(r"[\r\n]", v) or '"' in v and "'" in v:
        raise Unfit("a setting can't hold a line break, or both kinds of quotation mark")
    if '"' in v:
        return f"'{v}'"
    return f'"{v}"' if re.search(r"\s#|^\s|\s$|^['#]", v) else v


def save(new: dict[str, str]) -> None:
    """Into the .env, and the keys into a file of their own, apart from the runtime: the agent may read and search the
    runtime, and would meet them there. Keys that somebody has put into the .env go over too."""
    from .secrets import KEYS
    env = paths.ENV_FILE
    text = (env if env.is_file() else RUNTIME / ".env.example").read_text(encoding="utf-8-sig")
    keys = {k: v for k, v in {**(paths._read(env) if env.is_file() else {}), **new}.items() if k in KEYS and v}
    rest = {k: v for k, v in new.items() if k not in KEYS}
    if keys:
        at = Path(os.path.expanduser(paths.get("AGENT_KEYS_FILE"))) if paths.get("AGENT_KEYS_FILE") else \
            Path.home() / ".agent-keys" / f"{RUNTIME.name}-{hashlib.sha256(str(RUNTIME).encode()).hexdigest()[:6]}.env"
        _write(at, with_settings(at.read_text(encoding="utf-8-sig") if at.is_file() else
                                 "# The keys of an agent's runtime. Whoever has them can speak to the agent, or spend your money.\n", keys))
        rest |= {"AGENT_KEYS_FILE": str(at), **{k: "" for k in KEYS if k in paths._read(env)}}
        os.environ["AGENT_KEYS_FILE"] = str(at)
    _write(env, with_settings(text, rest))
    paths._dotenv.cache_clear()
    read = paths.from_file()
    if wrong := [k for k, v in new.items() if read.get(k, "") != v.strip()]:
        raise Unfit(f"{', '.join(wrong)} could not be written to {env} so that it reads the same")
    os.environ.update(new)
    # as load_env() would say it: the programs started from here must not take the keys for ones that the person has set
    os.environ["AGENT_FROM_ENV_FILE"] = ",".join(sorted({*filter(None, os.environ.get("AGENT_FROM_ENV_FILE", "").split(",")), *new}))


def _write(at: Path, text: str) -> None:
    """A file that only this user can read, from its first byte on."""
    from . import machine
    if not at.parent.exists():
        at.parent.mkdir(parents=True)
        machine.only_mine(at.parent)
    tmp = at.with_name(at.name + ".new")
    tmp.unlink(missing_ok=True)
    os.close(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    machine.only_mine(tmp)
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, at)


def quiet_hours(usual: tuple[int, int] = (23, 8)) -> tuple[int, int]:
    """From when to when (hours of the day) Operator isn't reminded of a sign-in that is ending; the same hour twice: they may be at any time."""
    try:
        start, end = (int(paths.get(k) or u) for k, u in zip(("QUIET_START_HOUR", "QUIET_END_HOUR"), usual))
        return (start, end) if 0 <= start < 24 and 0 <= end < 24 else usual
    except ValueError:
        return usual


def set_quiet_hours(said: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{1,2})(?::00)?\s*(?:-|–|to)\s*(\d{1,2})(?::00)?\s*", said)
    if not m or not all(0 <= int(h) < 24 for h in m.groups()):
        raise Unfit(f"{said!r} is not two whole hours, such as 23-8")
    save({"QUIET_START_HOUR": str(int(m[1])), "QUIET_END_HOUR": str(int(m[2]))})
    return int(m[1]), int(m[2])


# ------------------------------------------------------------------ how the next breaths think
def choose_mind(state: Path, engine, mind: str) -> str:
    """The full name of the one that the breaths use from the next on; "" for the one that the .env names."""
    name, p = mind.strip(), state / "model.json"
    if name.lower() in ("default", "auto", ""):
        p.unlink(missing_ok=True)
        return ""
    if engine.minds and name.lower() not in engine.minds and name not in engine.minds.values():
        raise Unfit(f"unknown model {mind!r}; choose {', '.join(engine.minds)}, or default")
    if not re.fullmatch(r"[\w.:/@+\[\]-]{1,120}", name):           # it goes onto a command line
        raise Unfit(f"{mind!r} is no name of a model")
    name = engine.minds.get(name.lower(), name)
    _keep(p, model=name, engine=engine.name)
    return name


def choose_effort(state: Path, level: str) -> str:
    """How much thinking they get; "" for what each drive has of its own."""
    level, p = level.strip().lower(), state / "effort.json"
    if level in ("default", "auto", ""):
        p.unlink(missing_ok=True)
        return ""
    if level not in EFFORTS:
        raise Unfit(f"unknown level {level!r}; choose one of {', '.join(EFFORTS)}, or default")
    _keep(p, level=level)
    return level


def chosen(state: Path, what: str) -> dict:
    """model.json or effort.json, as far as it can be read."""
    try:
        got = json.loads((state / f"{what}.json").read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep(p: Path, **row) -> None:
    from .store import write_json
    write_json(p, {**row, "set_at": datetime.now().isoformat(timespec="seconds")})
