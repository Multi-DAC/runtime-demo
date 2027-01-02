"""Matrix: a room with Operator and the agent's own account in it, on any server. It must not be encrypted: the body holds no
keys to such a room. The server's keepers can then read it, so a server of one's own is the place for this."""
from __future__ import annotations

import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import quote

import httpx

from .base import Channel, Heard, Refused, Trouble, not_answered

WAIT_S = 25
KINDS = ["m.room.message", "m.sticker", "m.room.encrypted"]
ONLY_THESE = {"types": []}


class Matrix(Channel):
    name, label = "matrix", "Matrix"
    keys, settings = ("MATRIX_TOKEN",), ("MATRIX_SERVER", "MATRIX_USER", "MATRIX_ROOM")
    limit = 12000                      # an event may have 65,536 bytes
    once = True                        # by the number of the try
    how = ("Make an account for the agent on a Matrix server. Make a room for the two of you with encryption OFF, let the agent's account into it,\n"
           "and take that account's access token (in Element: Settings, Help & About).")
    asks = {"MATRIX_SERVER": "The server's address (https://…)", "MATRIX_USER": "Your own name there (@you:server)",
            "MATRIX_ROOM": "The room's inner ID (!…; in Element: the room's settings, Advanced)"}

    def _call(self, method: str, path: str, **more) -> dict:
        return self.ask(method, self.have["MATRIX_SERVER"].rstrip("/") + path, headers=self._key() | more.pop("headers", {}), **more)

    def _key(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.have['MATRIX_TOKEN']}"}

    @property
    def _room(self) -> str:
        return f"/_matrix/client/v3/rooms/{quote(self.have['MATRIX_ROOM'], safe='')}"

    def check(self) -> str:
        server = self.have["MATRIX_SERVER"]
        if not re.match(r"https://|http://(localhost|127\.0\.0\.1)(:|/|$)", server):
            raise Trouble("MATRIX_SERVER must begin with https://, or everything is readable on the way")
        me = self._me()
        try:
            self._call("GET", f"{self._room}/state/m.room.encryption")
        except (Refused, Trouble):
            pass                       # there is no such setting: as it should be
        else:
            raise Trouble("the room is encrypted, and the runtime can't read such a room; make one with encryption off")
        here = set(self._call("GET", f"{self._room}/joined_members")["joined"])
        if self.have["MATRIX_USER"] not in here:
            raise Trouble(f"{self.have['MATRIX_USER']} is not in that room")
        return me + (f"; {len(here) - 2} others in the room can read all of it" if len(here) > 2 else "")

    def _me(self) -> str:
        if not getattr(self, "_name", None):
            self._name = self._call("GET", "/_matrix/client/v3/account/whoami")["user_id"]
        return self._name

    # ---------------------------------------------------------------- inbound
    def _hear(self, mark):
        room = self.have["MATRIX_ROOM"]
        only = {"room": {"rooms": [room], "timeline": {"limit": 50, "types": KINDS}, "state": ONLY_THESE, "ephemeral": ONLY_THESE, "account_data": ONLY_THESE},
                "presence": ONLY_THESE, "account_data": ONLY_THESE}
        got = self._call("GET", "/_matrix/client/v3/sync", timeout=httpx.Timeout(WAIT_S + 30.0, connect=15.0),
                         params={"filter": json.dumps(only), "timeout": WAIT_S * 1000 if mark else 0, **({"since": mark} if mark else {})})
        line = ((got.get("rooms") or {}).get("join") or {}).get(room, {}).get("timeline") or {}
        rows = line.get("events") or []
        if not mark:
            rows = not_answered(rows, lambda e: e.get("sender") == self._me())
        elif line.get("limited") and line.get("prev_batch"):                     # more has come than one look shows
            rows = self._between(line["prev_batch"], mark) + rows
        return [*((mark or "", e) for e in rows), *([(got["next_batch"], None)] if got["next_batch"] != mark else [])]

    def _between(self, end: str, start: str) -> list[dict]:
        out = []
        for _ in range(20):
            page = self._call("GET", f"{self._room}/messages", params={"dir": "b", "from": end, "to": start, "limit": 100, "filter": json.dumps({"types": KINDS})})
            out += page.get("chunk") or []
            end = page.get("end")
            if not end or not page.get("chunk"):
                break
        return out[::-1]

    def from_operator(self, raw) -> bool:
        return raw.get("sender") == self.have["MATRIX_USER"]

    def read(self, raw) -> Heard | None:
        if not self.from_operator(raw):
            if raw.get("sender") != self._me():
                self.stranger(str(raw.get("sender")))
            return None
        c, about, media = raw.get("content") or {}, "", []
        relates = c.get("m.relates_to") or {}
        if relates.get("rel_type") == "m.replace" or not c:        # an edit is not read on any channel; and one that was taken back is empty
            return None
        text, kind = c.get("body") or "", c.get("msgtype")
        if raw.get("type") == "m.room.encrypted":
            text = "(an encrypted message, which the runtime can't read: the room must have encryption off)"
        elif str(c.get("url", "")).startswith("mxc://"):
            name = c.get("filename") or (text if kind != "m.audio" or "." in text else None)
            media = [self._file(c["url"], name, kind == "m.audio")]
            text = text if c.get("filename") and c["filename"] != text else ""
        elif kind == "m.location":
            text = f"(a place: {text} {c.get('geo_uri', '')})"
        if to := (relates.get("m.in_reply_to") or {}).get("event_id"):
            about, text = self._said(to), re.sub(r"\A(> .*\n)+\n?", "", text)
        return Heard(ref=raw["event_id"], text=text, media=media, about=about, order=raw.get("origin_server_ts"))

    def _said(self, event: str) -> str:
        try:
            return str(self._event(event)["content"].get("body") or "")
        except (Refused, Trouble, httpx.HTTPError, ValueError, KeyError):
            return ""

    def _event(self, event: str) -> dict:
        return self._call("GET", f"{self._room}/event/{quote(event, safe='')}")

    def _file(self, url: str, name: str | None, spoken: bool) -> str:
        at = self.have["MATRIX_SERVER"].rstrip("/") + "/_matrix/client/v1/media/download/" + "/".join(quote(x, safe="") for x in url[6:].split("/", 1))
        return self.take_file("file", lambda: self.download(at, self._key()), name, spoken=spoken)

    # ---------------------------------------------------------------- outbound
    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        return self._send({"msgtype": "m.text", "body": piece, "m.mentions": {}}, mark, bool(answers))

    def _send(self, content: dict, mark: str, placed: bool = False) -> int | None:
        event = self._call("PUT", f"{self._room}/send/m.room.message/{mark}", json=content)["event_id"]
        return self._event(event).get("origin_server_ts") if placed else None

    def typing(self) -> None:
        self._call("PUT", f"{self._room}/typing/{quote(self._me(), safe='')}", json={"typing": True, "timeout": 6000})

    def _put(self, path: Path, caption: str, kind: str) -> None:
        import uuid
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as fh:
            url = self._call("POST", "/_matrix/media/v3/upload", params={"filename": path.name}, content=fh, headers={"Content-Type": mime}, timeout=300.0)["content_uri"]
        what = {"image": "m.image", "audio": "m.audio", "video": "m.video"}.get(mime.split("/")[0], "m.file")
        self._send({"msgtype": what, "body": caption or path.name, "filename": path.name, "url": url, "info": {"mimetype": mime, "size": path.stat().st_size}},
                   uuid.uuid4().hex)
