"""Hearing: transcribe a voice note with faster-whisper, locally. Optional; degrades to a path if absent."""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("body.transcribe")
_model = None


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def _load(size: str):
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        device = "cuda" if os.environ.get("WHISPER_DEVICE") == "cuda" else "cpu"
        compute = "float16" if device == "cuda" else "int8"
        log.info("loading whisper %s on %s", size, device)
        _model = WhisperModel(size, device=device, compute_type=compute)
    return _model


def transcribe(path: str | Path, size: str = "small", language: str | None = "en") -> str:
    """Return the transcript text, or '' on failure (the caller keeps the file path either way)."""
    try:
        model = _load(size)
        segments, info = model.transcribe(str(path), language=language, vad_filter=True, beam_size=5)
        text = " ".join(s.text.strip() for s in segments).strip()
        log.info("transcribed %s: %d chars (%.0fs audio)", Path(path).name, len(text), info.duration)
        return text
    except Exception as e:  # noqa: BLE001
        log.warning("transcription failed for %s: %s", path, e)
        return ""
