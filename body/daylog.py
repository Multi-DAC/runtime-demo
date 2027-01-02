"""The daily log: memory/YYYY-MM-DD.md, in the format Agent has kept since January.

    **HH:MM:SS** — Speaker: text
"""
from __future__ import annotations

import time
import re
from datetime import datetime
from pathlib import Path

from . import paths
from .secrets import redacted
from .store import on_disk

CAP = 6000
TRIES, PAUSE_S = 6, 0.1


def quoted(text: str) -> str:
    """What somebody else wrote, each line of it marked: none can pass for the body's own words or for Operator's."""
    return "\n".join(f"> {ln}" for ln in text.splitlines())


def _home() -> Path:
    return paths.home()


def said(text: str) -> str:
    """A line in what somebody said that looks like the head of an entry would be taken for one, in anybody's name."""
    return re.sub(r"\n(\s*)(?=\*\*\d{1,2}:\d{2})", r"\n\1> ", text)


def as_kept(text: str) -> str:
    """Somebody's words as they stand in the log, but for their length."""
    return said(redacted((text or "").strip()))      # this file is committed, and pushed


def append(speaker: str, text: str, when: datetime | None = None) -> Path:
    when = when or datetime.now()
    text = as_kept(text)
    if len(text) > CAP:
        text = text[:CAP] + f" … [{len(text) - CAP} more chars not logged]"
    path = _home() / "memory" / f"{when.date().isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    for n in range(TRIES):
        try:
            new = not path.exists()
            with path.open("a", encoding="utf-8") as fh:
                fh.write((f"# {when.date().isoformat()}\n" if new else "") + f"\n**{when.strftime('%H:%M:%S')}** — {speaker}: {text}\n")
                on_disk(fh)
            return path
        except PermissionError:            # another program has it open
            if n == TRIES - 1:
                raise
            time.sleep(PAUSE_S)
    return path
