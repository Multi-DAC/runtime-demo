"""Where things are. Hooks and tools read this in processes of their own, so it needs only the standard library.

A value comes from the environment, then from the runtime's .env, then from the default. The body hands every breath
its paths in the environment; a session opened at the terminal has only the .env."""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
ENV_FILE = Path(os.environ.get("AGENT_ENV_FILE") or RUNTIME / ".env")      # the tests name one that isn't there
# All that the file with the keys may set: each channel's (body/channels/), and the one for a model's API
KEYS = {"AGENT_API_KEY", "TELEGRAM_BOT_TOKEN", "DISCORD_BOT_TOKEN", "SLACK_BOT_TOKEN", "MATRIX_TOKEN", "EMAIL_PASSWORD", "AGENT_PAGE_SECRET", "AGENT_PAGE_KEY", "AGENT_BACKUP_PASSPHRASE"}
_LINE = re.compile(r"""\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(?:(["'])(.*?)\2\s*(?:\#.*)?|(.*?)(?:\s+\#.*)?|\#.*)\s*""")


def _read(file: Path) -> dict[str, str]:
    out = {}
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return out
    for ln in lines:
        m = _LINE.fullmatch(ln)
        if m:
            out[m.group(1)] = (m.group(3) if m.group(2) else m.group(4) or "").strip()        # a backslash is a backslash
    return out


@lru_cache(maxsize=1)
def _dotenv() -> dict[str, str]:
    """The .env, and the file it names for the keys. That one lies apart from the runtime, which the agent may read and search."""
    out = _read(ENV_FILE)
    at = out.get("AGENT_KEYS_FILE") if ENV_FILE.is_file() else os.environ.get("AGENT_KEYS_FILE")      # see ruled()
    return {**out, **{k: v for k, v in _read(Path(os.path.expanduser(at))).items() if v and k in KEYS}} if at else out


def look_again() -> None:
    """A body runs for weeks, and the setup may be run beside it."""
    _dotenv.cache_clear()


def from_file() -> dict[str, str]:
    """What the .env and the file with the keys say."""
    return dict(_dotenv())


def with_keys() -> list[Path]:
    """The files that hold the body's keys, or may."""
    return [ENV_FILE, *(Path(os.path.expanduser(at)) for at in dict.fromkeys((_dotenv().get("AGENT_KEYS_FILE"), os.environ.get("AGENT_KEYS_FILE"))) if at)]


def ruled(name: str, default: str = "") -> str:
    """For what decides whose word counts and what the agent may do: where there is a .env, it alone says so. The environment
    of this user can be changed by any program that runs as them."""
    return (_dotenv().get(name) if ENV_FILE.is_file() else os.environ.get(name)) or default


def load_env() -> None:
    """Put the .env into this process's environment. What is there already wins, even when it is empty."""
    mine = [k for k in _dotenv() if k not in os.environ]
    for k in mine:
        os.environ[k] = _dotenv()[k]
    if mine:
        os.environ["AGENT_FROM_ENV_FILE"] = ",".join(sorted({*mine, *filter(None, os.environ.get("AGENT_FROM_ENV_FILE", "").split(","))}))


def renew(name: str) -> None:
    """Take this one from the .env again, if that is where the body had it from: it may have been changed since."""
    if name and name in os.environ.get("AGENT_FROM_ENV_FILE", "").split(","):
        os.environ[name] = _dotenv().get(name, "")


def get(name: str, default: str = "") -> str:
    return os.environ.get(name) or _dotenv().get(name) or default


def _at(name: str, *parts: str) -> Path:
    return Path(os.path.expanduser(get(name, str(Path.home().joinpath(*parts)))))


def home() -> Path:
    """The self tree."""
    return _at("AGENT_HOME", "agent")


def runtime() -> Path:
    return Path(get("AGENT_RUNTIME", str(RUNTIME)))


def state() -> Path:
    return Path(get("AGENT_STATE_DIR", str(runtime() / "state")))


def repos() -> Path:
    return _at("AGENT_REPOS", "agent-repos")


def archive() -> Path:
    return _at("AGENT_ARCHIVE", "old-runtime")


def postbox() -> Path:
    return _at("AGENT_POSTBOX", "Inbox", "Agent")


def workshop() -> Path:
    return _at("AGENT_WORKSHOP", "agent-scratch", "runtime-workshop")
