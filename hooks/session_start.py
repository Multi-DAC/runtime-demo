"""SessionStart hook: the orientation for a session opened at the terminal, and the short one after a compaction. Not on
a resume, and not for a session the body opens: that one has it in its first prompt (body/session.py). It also writes down where the session's transcript is, for the engines that don't keep them by folder."""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RUNTIME), str(RUNTIME / "hooks")]
sys.stdout.reconfigure(encoding="utf-8")

import wire  # noqa: E402


def note_transcript(call: wire.Call) -> None:
    from body import engines, paths
    engine = engines.active()
    if not call.transcript or engine.transcript_dir(paths.home()):
        return
    book = paths.state() / "transcripts.jsonl"
    row = {"session": call.session, "engine": engine.name, "path": call.transcript}
    if book.exists() and any(json.loads(ln).get("path") == call.transcript for ln in book.read_text(encoding="utf-8").splitlines() if ln):
        return
    with book.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({**row, "at": datetime.now().isoformat(timespec="seconds")}) + "\n")


def engine_limit() -> int:
    try:
        from body import engines
        return engines.active().hook_says
    except Exception:  # noqa: BLE001
        return 0


def main() -> int:
    try:
        call = wire.read()
    except wire.Unreadable:
        call = wire.Call()
    try:
        note_transcript(call)
    except Exception:  # noqa: BLE001 — a session that is not written down must still open
        pass
    if call.source == "resume" or call.source != "compact" and os.environ.get("AGENT_BODY_BREATH") == "1":
        return 0
    try:
        from body.boot import compose
        context = compose(after_compaction=(call.source == "compact"))
    except Exception as e:  # noqa: BLE001
        context = (f"# Orientation failed to compose ({type(e).__name__}: {e}).\n"
                   "Read memory/handoff.md yourself and use the timeline tool.")
    limit = engine_limit()
    if limit and len(context) > limit:
        from body import paths
        whole = paths.state() / "orientation.md"
        whole.write_text(context, encoding="utf-8")
        context = f"(This is longer than a hook may say here. Read the whole of it first: {whole})\n\n{context}"[:limit]
    return call.add_context(context)


if __name__ == "__main__":
    sys.exit(main())
