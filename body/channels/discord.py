"""Discord: the private chat between Operator and a bot. It is asked every few seconds; a bot that only reads its own private
chat needs no open connection and none of Discord's "privileged intents"."""
from __future__ import annotations

import json
from pathlib import Path

from .base import Channel, Heard, Refused, Trouble, not_answered

API = "https://discord.com/api/v10"
AGENT = "DiscordBot (https://github.com/Multi-DAC/perseverantia, 1.0)"      # Discord wants a program to say what it is, in this form
SPOKEN, NO_PREVIEWS, FORWARD = 1 << 13, 1 << 2, 1


class Discord(Channel):
    name, label = "discord", "Discord"
    keys, settings = ("DISCORD_BOT_TOKEN",), ("DISCORD_USER_ID",)
    limit = 2000
    file_limit = 20 * 2 ** 20
    once = True                        # by the nonce
    how = ("At https://discord.com/developers/applications make an application; under Bot, take its token. Under Installation, add it to a\n"
           "server that you are on (one of your own will do): a bot can write only to people it shares a server with.")
    asks = {"DISCORD_USER_ID": "Your own user ID (Settings, Advanced, Developer Mode on; then click your name and choose Copy User ID)"}

    def _call(self, method: str, path: str, **more) -> dict | list:
        return self.ask(method, API + path, headers={"Authorization": f"Bot {self.have['DISCORD_BOT_TOKEN']}", "User-Agent": AGENT}, **more)

    def check(self) -> str:
        if not self.have["DISCORD_USER_ID"].isdigit():
            raise Trouble("DISCORD_USER_ID is a long number, not a name")
        who = self._call("GET", "/users/@me").get("username")
        self._chat()
        return f"{who}"

    def _chat(self) -> str:
        if not getattr(self, "_dm", None):
            self._dm = self._call("POST", "/users/@me/channels", json={"recipient_id": self.have["DISCORD_USER_ID"]})["id"]
        return self._dm

    # ---------------------------------------------------------------- inbound
    def _hear(self, mark):
        if mark:
            self.rest()
        rows = self._call("GET", f"/channels/{self._chat()}/messages", params={"limit": 100, **({"after": mark} if mark else {})})
        rows = sorted(rows, key=lambda m: int(m["id"]))
        if not mark:
            rows = not_answered(rows, lambda m: not self.from_operator(m))
            if not rows:
                self.rest()
        return [(m["id"], m) for m in rows]

    def from_operator(self, raw) -> bool:
        return str((raw.get("author") or {}).get("id")) == self.have["DISCORD_USER_ID"] and not raw.get("webhook_id")

    def read(self, raw) -> Heard | None:
        if not self.from_operator(raw):
            return None                # the agent's own
        to = raw.get("message_reference") or {}
        forwarded = [s["message"] for s in raw.get("message_snapshots") or []] if to.get("type") == FORWARD else []
        asked = raw.get("poll") or {}
        text = "\n".join(filter(None, [raw.get("content"), *(f"(a sticker {s.get('name')})" for s in raw.get("sticker_items") or []),
                                       f"(a poll: {(asked.get('question') or {}).get('text')})" if asked else ""]))
        media = [self._file(a, raw) for m in (raw, *forwarded) for a in m.get("attachments") or []]
        if not (text or media or forwarded):
            text = f"(a message of a kind the runtime can't read: type {raw.get('type')})"
        return Heard(ref=raw["id"], sender=raw["author"].get("global_name") or raw["author"].get("username") or "Operator", text=text, media=media,
                     about="" if forwarded else (raw.get("referenced_message") or {}).get("content") or "", order=int(raw["id"]),
                     passed_on=[("someone", m.get("content") or "(no text)") for m in forwarded])

    def _file(self, a: dict, m: dict) -> str:
        spoken = bool((m.get("flags") or 0) & SPOKEN) or str(a.get("content_type")).startswith("audio/")
        return self.take_file("file", lambda: self.download(a["url"]), a.get("filename"), spoken=spoken)

    # ---------------------------------------------------------------- outbound
    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        said = self._call("POST", f"/channels/{self._chat()}/messages", json={"content": piece, "nonce": mark, "enforce_nonce": True,
                                                                              "allowed_mentions": {"parse": []}, "flags": NO_PREVIEWS})
        return int(said["id"])

    def typing(self) -> None:
        self._call("POST", f"/channels/{self._chat()}/typing")

    def _put(self, path: Path, caption: str, kind: str) -> None:
        if kind == "sticker":
            raise Refused("Discord takes no stickers from a bot here; send it as a picture")
        with path.open("rb") as fh:
            self._call("POST", f"/channels/{self._chat()}/messages", timeout=300.0, files={"files[0]": (path.name, fh)},
                       data={"payload_json": json.dumps({"content": caption[:self.limit], "allowed_mentions": {"parse": []}})})
