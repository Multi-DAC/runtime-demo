"""Configuration for the body: paths, models, secrets. One place."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RUNTIME = Path(__file__).resolve().parent.parent

# The minds, named once. set_model reads these. config/claude-settings.json (the subagents' default) is JSON
# and cannot, so a test checks that it agrees.
OPUS = "claude-opus-5-6"
FABLE = "claude-fable-5-2"
SPARE = "claude-opus-5-5"    # when Opus 5.6 is overloaded or capped


@dataclass(frozen=True)
class Config:
    runtime: Path
    home: Path                 # the self tree (AGENT_HOME)
    archive: Path              # the old body, read-only
    repos: Path                # Agent's own repositories
    state_dir: Path
    claude_bin: str
    python_bin: str
    self_model: str
    fallback_model: str
    housekeeping_model: str
    effort_conversation: str
    effort_drive: str
    telegram_token: str
    telegram_chat_id: str
    quiet_start: int           # hour, local
    quiet_end: int
    breath_timeout_conversation: int
    breath_timeout_drive: int

    drives_file: Path = RUNTIME / "config" / "drives.json"
    voice: str = "en-GB-RyanNeural"
    whisper_model: str = "small"
    autocompact: str = "300000"      # tokens; "auto" lets Claude Code choose (near the 1M window)
    conversation_grace_s: int = 180  # after answering Operator, wait this long for a follow-up before a drive
    cap_snooze_min: int = 15         # after a usage cap (self and fallback both refused), hold drives this long
    voice_every_message: bool = True # every message to Operator also arrives spoken in Agent's voice
    postbox: Path = Path(r"C:\Users\user\Inbox\Agent")   # where another agent leaves files for Agent (AGENT_POSTBOX)
    stream: bool = True              # Operator's messages reach a running breath (body/midbreath.py); AGENT_STREAM=0: they wait
    memory_alarm_gb: int = 24        # one process committing this much is reported to Operator and Agent; 0 = off

    @property
    def settings_file(self) -> Path:
        return self.runtime / "config" / "claude-settings.json"

    @property
    def mcp_file(self) -> Path:
        return self.runtime / "config" / "mcp.json"


def load() -> Config:
    load_dotenv(RUNTIME / ".env", override=False)
    home = Path(os.environ.get("AGENT_HOME", r"C:\Users\user\agent"))
    state = Path(os.environ.get("AGENT_STATE_DIR", str(RUNTIME / "state")))
    state.mkdir(parents=True, exist_ok=True)
    return Config(
        runtime=RUNTIME,
        home=home,
        archive=Path(os.environ.get("AGENT_ARCHIVE", r"C:\Users\user\old-runtime")),
        repos=Path(os.environ.get("AGENT_REPOS", r"C:\Users\user\agent-repos")),
        state_dir=state,
        claude_bin=os.environ.get("CLAUDE_BIN", str(Path.home() / ".local" / "bin" / "claude.exe")),
        python_bin=str(RUNTIME / ".venv" / "Scripts" / "python.exe"),
        self_model=os.environ.get("AGENT_SELF_MODEL", OPUS),
        fallback_model=os.environ.get("FALLBACK_MODEL", SPARE),
        housekeeping_model=os.environ.get("AGENT_HOUSEKEEPING_MODEL", OPUS),
        effort_conversation=os.environ.get("EFFORT_CONVERSATION", "xhigh"),
        effort_drive=os.environ.get("EFFORT_DRIVE", "high"),
        telegram_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        quiet_start=int(os.environ.get("QUIET_START_HOUR", "23")),
        quiet_end=int(os.environ.get("QUIET_END_HOUR", "8")),
        breath_timeout_conversation=int(os.environ.get("BREATH_TIMEOUT_CONVERSATION", "0")),  # 0 = no limit
        breath_timeout_drive=int(os.environ.get("BREATH_TIMEOUT_DRIVE", "0")),                # 0 = no limit
        drives_file=Path(os.environ.get("AGENT_DRIVES_FILE", str(RUNTIME / "config" / "drives.json"))),
        voice=os.environ.get("AGENT_VOICE", "en-GB-RyanNeural"),
        whisper_model=os.environ.get("WHISPER_MODEL", "small"),
        autocompact=os.environ.get("AUTOCOMPACT", "300000"),
        conversation_grace_s=int(os.environ.get("CONVERSATION_GRACE_S", "180")),
        cap_snooze_min=int(os.environ.get("CAP_SNOOZE_MIN", "15")),
        voice_every_message=os.environ.get("VOICE_ON_EVERY_MESSAGE", "1").strip().lower() in ("1", "true", "yes", "on"),
        postbox=Path(os.environ.get("AGENT_POSTBOX", r"C:\Users\user\Inbox\Agent")),
        stream=os.environ.get("AGENT_STREAM", "1").strip().lower() in ("1", "true", "yes", "on"),
        memory_alarm_gb=int(os.environ.get("MEMORY_ALARM_GB", "24")),
    )
