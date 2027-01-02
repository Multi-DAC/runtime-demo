"""Slack: the private chat between Operator and an app of their own. It is asked every few seconds, as an app that is used in
one workspace only may; answers in a thread are found too."""
from __future__ import annotations

import html
import re
from pathlib import Path
from urllib.parse import urlsplit

from .base import Busy, Channel, Heard, Refused, Trouble, not_answered

API = "https://slack.com/api/"
REFUSED = {"msg_too_long", "no_text", "channel_not_found", "is_archived", "not_in_channel", "restricted_action", "cannot_dm_bot", "user_not_found",
           "messages_tab_disabled", "file_uploads_disabled", "too_many_attachments", "invalid_blocks"}
NOT_SAID = {"message_deleted", "message_changed", "channel_join", "channel_name", "bot_message", "tombstone", "reminder_add"}
PAGES = 20


class Slack(Channel):
    name, label = "slack", "Slack"
    keys, settings = ("SLACK_BOT_TOKEN",), ("SLACK_USER_ID",)
    how = ("At https://api.slack.com/apps make an app for your workspace. Under OAuth & Permissions give its bot the scopes im:history, im:write,\n"
           "chat:write, files:read and files:write, install it, and take the Bot User OAuth Token (xoxb-…). Under App Home, switch the Messages\n"
           "Tab on and allow messages from it.")
    asks = {"SLACK_USER_ID": "Your own member ID (your profile, the three dots, Copy member ID)"}

    def _call(self, method: str, **params) -> dict:
        r = self.client.post(API + method, data={k: v for k, v in params.items() if v is not None}, headers=self._key())
        if r.status_code == 429:
            raise Busy(float(r.headers.get("retry-after", 30)))
        r.raise_for_status()
        return self._answer(method, r.json())

    @staticmethod
    def _answer(method: str, data: dict) -> dict:
        if data.get("ok"):
            return data
        why = str(data.get("error"))
        raise (Refused if why in REFUSED else Trouble)(f"{method}: {why}" + (f", it needs {data['needed']}" if data.get("needed") else ""))

    def _key(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.have['SLACK_BOT_TOKEN']}"}

    def check(self) -> str:
        me = self._call("auth.test")
        self._chat()
        return f"{me.get('user')} in {me.get('team')}"

    def _chat(self) -> str:
        if not getattr(self, "_dm", None):
            self._dm = self._call("conversations.open", users=self.have["SLACK_USER_ID"])["channel"]["id"]
        return self._dm

    # ---------------------------------------------------------------- inbound
    def _hear(self, mark):
        if mark:
            self.rest()
        got, cursor = {}, None
        for _ in range(PAGES):
            page = self._call("conversations.history", channel=self._chat(), limit=100, cursor=cursor)
            got.update((m["ts"], m) for m in page["messages"])
            cursor = (page.get("response_metadata") or {}).get("next_cursor")
            if not (mark and cursor and min(got) > mark):        # the last hundred hold all that is new, as a rule
                break
        for m in [m for m in got.values() if mark and m.get("latest_reply", "") > mark]:
            new = self._call("conversations.replies", channel=self._chat(), ts=m["ts"], oldest=mark, limit=100)["messages"]
            got.update((r["ts"], {**r, "about": m.get("text") or ""}) for r in new if r["ts"] != m["ts"])
        rows = [got[ts] for ts in sorted(got)]
        rows = [m for m in rows if m["ts"] > mark] if mark else not_answered(rows, lambda m: not self.from_operator(m))
        if not (rows or mark):
            self.rest()
        return [(m["ts"], m) for m in rows]

    def from_operator(self, raw) -> bool:
        """An app can write under somebody's name, and its messages then say which app it was."""
        return raw.get("user") == self.have["SLACK_USER_ID"] and not (raw.get("bot_id") or raw.get("app_id"))

    def read(self, raw) -> Heard | None:
        if not self.from_operator(raw) or raw.get("subtype") in NOT_SAID:
            return None
        shared = [a for a in raw.get("attachments") or [] if a.get("is_share") or a.get("is_msg_unfurl")]
        text = plain(raw.get("text"))
        media = [self._file(f) for m in (raw, *shared) for f in m.get("files") or []]
        if not (text or media or shared):
            text = f"(a message of a kind the runtime can't read: {raw.get('subtype') or 'no text'})"
        return Heard(ref=raw["ts"], text=text, media=media, about=plain(raw.get("about")), order=int(raw["ts"].replace(".", "")),
                     passed_on=[(a.get("author_name") or "someone", plain(a.get("text") or a.get("fallback"))) for a in shared])

    def _file(self, f: dict) -> str:
        url = f.get("url_private_download") or f.get("url_private") or ""
        at = urlsplit(url)
        if at.scheme != "https" or not (at.hostname or "").endswith(".slack.com"):       # the key goes to Slack and to nobody else
            return f"{f.get('name') or 'a file'}, which is not in Slack itself: {url or 'no address given'}"
        spoken = f.get("subtype") == "slack_audio" or str(f.get("mimetype")).startswith("audio/")
        return self.take_file("file", lambda: self.download(url, self._key()), f.get("name"), spoken=spoken)

    # ---------------------------------------------------------------- outbound
    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        said = self._call("chat.postMessage", channel=self._chat(), text=html.escape(piece, quote=False), mrkdwn="false", unfurl_links="false",
                          unfurl_media="false")
        return int(said["ts"].replace(".", ""))

    def _put(self, path: Path, caption: str, kind: str) -> None:
        to = self._call("files.getUploadURLExternal", filename=path.name, length=path.stat().st_size)
        with path.open("rb") as fh:
            self.client.post(to["upload_url"], content=fh, timeout=300.0).raise_for_status()
        r = self.client.post(API + "files.completeUploadExternal", headers=self._key(), json={
            "files": [{"id": to["file_id"], "title": path.name}], "channel_id": self._chat(), **({"initial_comment": caption} if caption else {})})
        self._answer("files.completeUploadExternal", r.json())


def plain(text: str | None) -> str:
    """Slack writes a link as <address|its name>, and three signs as codes."""
    def link(m):
        to, _, name = m.group(1).partition("|")
        to = to.removeprefix("mailto:")
        return name if name in ("", to) and name else f"{name} ({to})" if name else to
    return html.unescape(re.sub(r"<([^<>]+)>", link, text or "")).strip()
