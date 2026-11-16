"""The daily log: memory/YYYY-MM-DD.md, in the format Agent has kept since January.

    **HH:MM:SS** — Speaker: text
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

CAP = 6000


def _home() -> Path:
    return Path(os.environ.get("AGENT_HOME", r"C:\Users\user\agent"))


def append(speaker: str, text: str, when: datetime | None = None) -> Path:
    when = when or datetime.now()
    text = (text or "").strip()
    if len(text) > CAP:
        text = text[:CAP] + f" … [{len(text) - CAP} more chars not logged]"
    path = _home() / "memory" / f"{when.date().isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", encoding="utf-8") as fh:
        if new:
            fh.write(f"# {when.date().isoformat()}\n")
        fh.write(f"\n**{when.strftime('%H:%M:%S')}** — {speaker}: {text}\n")
    return path
