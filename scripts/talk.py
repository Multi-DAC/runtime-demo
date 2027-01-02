"""Talk with the agent from a terminal.   python scripts/talk.py      It needs the channel `page` (body/channels/page.py)."""
from __future__ import annotations

import getpass
import sys
import threading
import time
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

import httpx  # noqa: E402

from body import paths  # noqa: E402

WHO = {"operator": "you", "agent": "agent", "body": "runtime"}


class Line:
    def __init__(self, address: str, say=print):
        self.http = httpx.Client(base_url=address, timeout=httpx.Timeout(60.0, connect=5.0))
        self.heard = self.said = 0
        self.busy, self.print, self.over = "", say, threading.Event()

    def enter(self, passphrase: str) -> bool:
        r = self.http.post("/api/enter", json={"passphrase": passphrase})
        if r.status_code != 200:
            self.print(r.json().get("error"))
            return False
        self.http.headers["Authorization"] = f"Bearer {r.json()['token']}"
        return True

    def look(self, wait: bool = True) -> None:
        r = self.http.get("/api/chat", params={"heard": self.heard, "said": self.said, "busy": self.busy, **({"wait": 1} if wait else {})})
        if r.status_code == 401:
            self.print("The runtime has started anew. Start this again and sign in.")
            self.over.set()
            return
        r.raise_for_status()
        got = r.json()
        if got["busy"] and got["busy"] != self.busy:
            self.print(f"  … {got['busy']}")
        self.heard, self.said, self.busy = got["heard"], got["said"], got["busy"]
        for m in got["rows"]:
            self.print(f"\n[{m['at'][5:16].replace('T', ' ')} {WHO[m['who']]}, {m['on']}] {m['text'] or ''}{' <' + m['file'] + '>' if m.get('file') else ''}")

    def follow(self) -> None:
        while not self.over.is_set():
            try:
                self.look()
            except (httpx.HTTPError, ValueError):
                time.sleep(3)

    def say(self, text: str) -> None:
        r = self.http.post("/api/say", json={"text": text})
        if r.status_code != 200:
            self.print(f"Not sent: {r.json().get('error')}")


def main() -> int:
    for stream in (sys.stdout, sys.stdin):
        stream.reconfigure(encoding="utf-8", errors="replace")
    from body.channels.page import PORT
    line = Line(f"http://127.0.0.1:{paths.ruled('AGENT_PAGE_PORT') or PORT}")
    try:
        if not any(line.enter(getpass.getpass("The passphrase from the setup: ")) for _ in range(3)):
            return 1
        line.look(wait=False)
    except httpx.ConnectError:
        print("Nobody answers. Is the agent running (scripts/status.py), and is `page` among AGENT_CHANNELS?")
        return 1
    threading.Thread(target=line.follow, daemon=True).start()
    print("\nWrite, and Enter sends it. An empty line does nothing; Ctrl+C ends this.")
    try:
        while not line.over.is_set():
            if text := input().strip():
                line.say(text)
    except (KeyboardInterrupt, EOFError):
        pass
    return 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
