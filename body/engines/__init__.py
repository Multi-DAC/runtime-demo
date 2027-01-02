"""What runs the mind: a CLI, or the body's own loop (direct). One file here for each; AGENT_ENGINE in .env chooses.
docs/ENGINES.md says how to add one.

    body/session.py  asks the engine for a turn and keeps the session's story (its id, its breaths, when it closes)
    hooks/wire.py    reads what the engine's CLI sends a hook and answers in its own form
    everything else  asks the engine for names and words: what it is called, how it says "limit", where it signs in"""
from __future__ import annotations

from importlib import import_module

from .. import paths
from .base import Engine

NAMES = {"claude_code": "ClaudeCode", "agy": "Agy", "codex": "Codex", "grok": "Grok", "copilot": "Copilot", "qwen": "Qwen",
         "direct": "Direct", "stub": "Stub"}
DEFAULT = "claude_code"


def find(name: str) -> type[Engine]:
    key = (name or DEFAULT).strip().lower().replace("-", "_")
    if key not in NAMES:
        raise ValueError(f"AGENT_ENGINE={name!r} is not an engine of this runtime; choose one of {', '.join(NAMES)}")
    return getattr(import_module(f".{key}", __name__), NAMES[key])


def active() -> type[Engine]:
    """The engine this body is set to use, for the parts that need its names and words and never run it."""
    return find(paths.get("AGENT_ENGINE", DEFAULT))
