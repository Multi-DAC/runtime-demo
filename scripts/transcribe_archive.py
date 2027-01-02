"""Transcribe the archived Telegram voice notes (self/chats/voice_messages/*.ogg) into
memory/telegram/voice-transcripts.jsonl, one line per file: {file, date, time, seconds, text}.
Resumable: files already present in the jsonl are skipped. CPU, faster-whisper 'small'.

    python scripts/transcribe_archive.py [more dirs...]
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
sys.stdout.reconfigure(encoding="utf-8")

from body.config import load  # noqa: E402
from body import transcribe  # noqa: E402

NAME_RE = re.compile(r"@(\d{2})-(\d{2})-(\d{4})_(\d{2})-(\d{2})-(\d{2})")   # audio_99@15-02-2026_12-34-16.ogg


def stamp(path: Path) -> tuple[str, str]:
    m = NAME_RE.search(path.name)
    if m:
        dd, mm, yyyy, hh, mi, ss = m.groups()
        return f"{yyyy}-{mm}-{dd}", f"{hh}:{mi}:{ss}"
    t = time.localtime(path.stat().st_mtime)
    return time.strftime("%Y-%m-%d", t), time.strftime("%H:%M:%S", t)


def main() -> int:
    cfg = load()
    args = sys.argv[1:]
    listed: list[Path] = []
    if "--list" in args:                      # explicit paths, one per line (e.g. Operator's voice notes from an export)
        lp = Path(args[args.index("--list") + 1])
        listed = [Path(l.strip()) for l in lp.read_text(encoding="utf-8").splitlines() if l.strip()]
        args = [a for a in args if a not in ("--list", str(lp))]
    dirs = ([] if listed else [cfg.home / "self" / "chats" / "voice_messages"]) + [Path(a) for a in args]
    out = cfg.home / "memory" / "telegram" / "voice-transcripts.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done_names, done_stamps = set(), set()
    if out.exists():
        for line in out.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
                done_names.add(row["file"])
                done_stamps.add((row.get("date"), row.get("time")))   # the same note can carry a different number in another export
            except (json.JSONDecodeError, KeyError):
                pass
    candidates = listed + [p for d in dirs if d.exists() for p in sorted(d.glob("*.ogg"))]
    files = [p for p in candidates if p.exists() and p.name not in done_names and stamp(p) not in done_stamps]
    print(f"{len(files)} voice notes to transcribe ({len(candidates) - len(files)} already done or duplicates)")
    t0 = time.time()
    with out.open("a", encoding="utf-8") as fh:
        for i, p in enumerate(files, 1):
            d, t = stamp(p)
            text = transcribe.transcribe(p, size=cfg.whisper_model)
            fh.write(json.dumps({"file": p.name, "date": d, "time": t, "text": text}, ensure_ascii=False) + "\n")
            fh.flush()
            if i % 10 == 0 or i == len(files):
                print(f"{i}/{len(files)} · {time.time() - t0:.0f}s elapsed · last: {d} {t} {text[:60]!r}")
    print("done")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
