"""Configuration for the body: paths, models, secrets. One place."""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path


from . import channels, engines, paths
from .machine import venv_python

RUNTIME = Path(__file__).resolve().parent.parent
log = logging.getLogger("body.config")


@dataclass(frozen=True)
class Config:
    runtime: Path
    home: Path                 # the self tree (AGENT_HOME)
    archive: Path              # the old body, read-only
    repos: Path                # Agent's own repositories
    state_dir: Path
    python_bin: str
    self_model: str
    fallback_model: str
    housekeeping_model: str
    effort_conversation: str
    effort_drive: str
    quiet_start: int           # hour, local
    quiet_end: int
    breath_timeout_conversation: int
    breath_timeout_drive: int

    channels: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)      # where Operator can be reached, the usual one first; the keys are in it
    drives_file: Path = RUNTIME / "config" / "drives.json"
    voice: str = "en-GB-RyanNeural"
    whisper_model: str = "small"
    autocompact: str = "300000"      # tokens at which Claude Code compacts; "auto" lets it choose. Other engines: rotate_at_tokens
    conversation_grace_s: int = 180  # after answering Operator, wait this long for a follow-up before a drive
    cap_snooze_min: int = 15         # after a usage cap (self and fallback both refused), hold drives this long
    voice_every_message: bool = False # every message to Operator also arrives spoken in Agent's voice
    postbox: Path = paths.postbox()   # where another agent leaves files for Agent (AGENT_POSTBOX)
    stream: bool = True              # Operator's messages reach a running breath (body/midbreath.py); AGENT_STREAM=0: they wait
    engine: str = "claude_code"      # which CLI runs the mind (body/engines/)
    program: str = ""                # its executable; "" for the engine's default
    rotate_at_tokens: int = 0        # close the session, after a handoff, once its context is this large; 0 = never
    rotate_after_compactions: int = 0
    memory_alarm_gb: int = 24        # one process committing this much is reported to Operator and Agent; 0 = off


def number(name: str, usual: int) -> int:
    """A setting that is a number. Left empty it is the usual one; so is one that is none, and the log says so: a slip there must not keep the body from starting."""
    said = os.environ.get(name, "").strip()
    try:
        return int(said) if said else usual
    except ValueError:
        log.error("%s is %r in .env, which is not a whole number; %s is used", name, said[:40], usual)
        return usual


def load() -> Config:
    paths.load_env()
    e = os.environ.get
    engine = engines.active()
    venv = venv_python(RUNTIME)
    state = Path(e("AGENT_STATE_DIR", str(RUNTIME / "state")))
    state.mkdir(parents=True, exist_ok=True)
    return Config(
        runtime=RUNTIME,
        home=paths.home(),
        archive=paths.archive(),
        repos=paths.repos(),
        state_dir=state,
        python_bin=str(venv if venv.is_file() else sys.executable),      # hooks and the tool server run on it too
        self_model=e("AGENT_SELF_MODEL") or engine.default_mind,
        fallback_model=e("AGENT_FALLBACK_MODEL") or engine.spare_mind,
        housekeeping_model=e("AGENT_HOUSEKEEPING_MODEL") or engine.default_mind or e("AGENT_SELF_MODEL", ""),
        effort_conversation=e("EFFORT_CONVERSATION", "xhigh"),
        effort_drive=e("EFFORT_DRIVE", "high"),
        channels={n: channels.settings(n) for n in channels.chosen()},
        quiet_start=number("QUIET_START_HOUR", 23),
        quiet_end=number("QUIET_END_HOUR", 8),
        breath_timeout_conversation=number("BREATH_TIMEOUT_CONVERSATION", 0),  # 0 = no limit
        breath_timeout_drive=number("BREATH_TIMEOUT_DRIVE", 0),                # 0 = no limit
        drives_file=Path(e("AGENT_DRIVES_FILE", str(RUNTIME / "config" / "drives.json"))),
        voice=e("AGENT_VOICE", "en-GB-RyanNeural"),
        whisper_model=e("WHISPER_MODEL", "small"),
        autocompact=e("AUTOCOMPACT", "300000"),
        conversation_grace_s=number("CONVERSATION_GRACE_S", 180),
        cap_snooze_min=number("CAP_SNOOZE_MIN", 15),
        voice_every_message=e("VOICE_ON_EVERY_MESSAGE", "0").strip().lower() in ("1", "true", "yes", "on"),
        postbox=paths.postbox(),
        stream=e("AGENT_STREAM", "1").strip().lower() in ("1", "true", "yes", "on"),
        engine=engine.name,
        program=e("AGENT_PROGRAM", "").strip(),
        rotate_at_tokens=number("ROTATE_AT_TOKENS", engine.rotate_at_tokens),
        rotate_after_compactions=number("ROTATE_AFTER_COMPACTIONS", engine.rotate_after_compactions),
        memory_alarm_gb=number("MEMORY_ALARM_GB", 24),
    )
