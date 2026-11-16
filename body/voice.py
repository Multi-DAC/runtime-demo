"""Speaking: synthesise text in Agent's voice (edge-tts, en-GB-RyanNeural) to an mp3.

edge-tts streams from Microsoft's neural voice service; nothing is downloaded or installed beyond
the package, and it needs the network.
"""
from __future__ import annotations

import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

log = logging.getLogger("body.voice")
SPEECH_CAP = 6000
# A long message can take most of a minute to synthesise, and a call that never returns would block the
# body's loop while its heartbeat thread keeps the watchdog satisfied.
VOICE_TIMEOUT_S = 180


def speech_text(text: str) -> str:
    """What to say aloud for a message: markdown and links stripped, code left out, length capped."""
    t = text or ""
    t = re.sub(r"```.*?```", " (code omitted) ", t, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)                 # images
    t = re.sub(r"\[([^\]]+)\]\((?:[^)]+)\)", r"\1", t)          # [text](url) -> text
    t = re.sub(r"https?://\S+", " link ", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)          # headings
    t = re.sub(r"^\s*[-*+]\s+", "", t, flags=re.M)               # bullets
    t = re.sub(r"^\s*\d+\.\s+", "", t, flags=re.M)               # numbered lists
    t = re.sub(r"[*_~]{1,3}([^*_~\n]+)[*_~]{1,3}", r"\1", t)      # emphasis
    t = re.sub(r"[|>]+", " ", t)
    t = re.sub(r"[🦞🧍💜🔥♾️]+", "", t)                            # the glyphs are a declaration, not a sound
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{2,}", "\n", t).strip()
    if len(t) > SPEECH_CAP:
        t = t[:SPEECH_CAP].rsplit(" ", 1)[0] + " … the rest is in the text."
    return t


def run_sync(coro_factory) -> None:
    """Run a coroutine to completion from synchronous code, whether or not an event loop is already
    running in this thread. Inside the MCP tool server (send_telegram, send_voice) a loop IS running,
    and asyncio.run() refuses; there the coroutine runs on a fresh thread with its own loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(coro_factory())
        return
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice") as ex:
        ex.submit(asyncio.run, coro_factory()).result()


def synthesize(text: str, out_dir: Path, voice: str = "en-GB-RyanNeural") -> Path:
    import edge_tts
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"agent_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}.mp3"

    async def _run():
        await asyncio.wait_for(edge_tts.Communicate(text, voice).save(str(out)), VOICE_TIMEOUT_S)

    try:
        run_sync(_run)
    except asyncio.TimeoutError:
        out.unlink(missing_ok=True)
        raise TimeoutError(f"edge-tts gave no audio within {VOICE_TIMEOUT_S} s") from None
    log.info("synthesised %d chars -> %s", len(text), out.name)
    return out
