"""Parse a Telegram Desktop HTML export (messages*.html) into the JSON shape the index ingests.

    python telegram_html.py <export folder> <out.json> [voice-list.txt]

Writes {"name", "type", "messages": [{"id", "type": "message", "date", "from", "text",
"media_type", "file", "reply_to"}]}; dates are the local wall time from the page (offset dropped).
Display names are normalised ("C" -> "Operator"). With a third argument, also writes the paths of
Operator's voice notes, one per line, for the transcriber.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

NAMES = {"C": "Operator", "Operator": "Operator", "Agent": "Agent"}
MEDIA = [("a.media_voice_message", "voice_message"), ("a.media_audio_file", "audio_file"), ("a.photo_wrap", "photo"),
         ("a.media_video", "video_file"), ("a.animated_wrap", "animation"), ("a.sticker_wrap", "sticker"),
         ("a.media_file", "file")]


def _pages(folder: Path) -> list[Path]:
    def key(p: Path) -> int:
        m = re.fullmatch(r"messages(\d*)\.html", p.name)
        return int(m.group(1) or 1) if m else 10**9
    return sorted((p for p in folder.glob("messages*.html") if re.fullmatch(r"messages\d*\.html", p.name)), key=key)


def _date(title: str) -> str:
    for fmt in ("%d.%m.%Y %H:%M:%S UTC%z", "%d.%m.%Y %H:%M:%S"):
        try:
            return datetime.strptime(title.strip(), fmt).replace(tzinfo=None).isoformat(timespec="seconds")
        except ValueError:
            continue
    return title.strip()


def _text(div) -> str:
    if div is None:
        return ""
    for br in div.find_all("br"):
        br.replace_with("\n")
    return re.sub(r"[ \t]+\n", "\n", div.get_text()).strip()


def parse(folder: Path) -> dict:
    messages = []
    sender = None
    for page in _pages(folder):
        soup = BeautifulSoup(page.read_text(encoding="utf-8", errors="replace"), "html.parser")
        for div in soup.select("div.message"):
            classes = div.get("class", [])
            if "service" in classes or "default" not in classes:
                continue
            mid = int(re.sub(r"\D", "", div.get("id", "0")) or 0)
            date_div = div.select_one(".pull_right.date")
            when = _date(date_div["title"]) if date_div and date_div.has_attr("title") else ""
            fn = div.select_one(".from_name")
            if fn is not None:
                raw = fn.get_text(strip=True)
                sender = NAMES.get(raw, raw)
            # a "joined" message keeps the previous sender
            text = _text(div.select_one(".body > .text") or div.select_one(".text"))
            media_type, file = None, None
            for sel, kind in MEDIA:
                a = div.select_one(sel)
                if a is not None:
                    media_type, file = kind, a.get("href")
                    if kind == "file" and not text:
                        t = a.select_one(".title")
                        text = f"[file: {t.get_text(strip=True)}]" if t else text
                    break
            reply = div.select_one(".reply_to a")
            reply_to = int(re.sub(r"\D", "", reply.get("href", "")) or 0) if reply else None
            messages.append({"id": mid, "type": "message", "date": when, "from": sender or "?", "text": text,
                             "media_type": media_type, "file": file, "reply_to": reply_to})
    messages.sort(key=lambda m: (m["date"], m["id"]))
    return {"name": "Agent", "type": "personal_chat", "source": str(folder), "messages": messages}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    folder, out = Path(sys.argv[1]), Path(sys.argv[2])
    data = parse(folder)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    msgs = data["messages"]
    by_sender = {}
    for m in msgs:
        by_sender[m["from"]] = by_sender.get(m["from"], 0) + 1
    voices = [m for m in msgs if m["media_type"] == "voice_message"]
    operator_voices = [m for m in voices if m["from"] == "Operator"]
    print(f"{len(msgs)} messages {msgs[0]['date'][:10]} -> {msgs[-1]['date'][:10]}; senders {by_sender}; "
          f"with text {sum(1 for m in msgs if m['text'])}; voice notes {len(voices)} of which Operator's {len(operator_voices)}")
    if len(sys.argv) > 3:
        lst = Path(sys.argv[3])
        lst.write_text("\n".join(str(folder / m["file"]) for m in operator_voices if m["file"]) + "\n", encoding="utf-8")
        print(f"wrote {len(operator_voices)} voice paths to {lst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
