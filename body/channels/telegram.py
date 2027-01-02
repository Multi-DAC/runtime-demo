"""Telegram's Bot API: a long poll for what comes, plain text out, files both ways.

Anyone can write to a bot. Only the private chat whose number is TELEGRAM_CHAT_ID is Operator's; in a group, others
would speak with Operator's voice."""
from __future__ import annotations

import logging
import re
from pathlib import Path

import httpx

from ..secrets import redacted
from .base import Busy, Channel, Heard, Refused, Trouble

log = logging.getLogger("body.channels")
API = "https://api.telegram.org/bot{token}/{method}"
FILE = "https://api.telegram.org/file/bot{token}/{path}"
WAIT_S = 25
PHOTO, KIND = {".jpg", ".jpeg", ".png"}, {".mp3": "audio", ".m4a": "audio", ".ogg": "voice", ".oga": "voice", ".opus": "voice",
                                          ".mp4": "video", ".webp": "sticker", ".tgs": "sticker"}
KINDS = ("photo", "audio", "voice", "video", "document", "sticker")
STICKER_ID = re.compile(r"[\w-]{20,200}")
LOOKS = {"ok": "success", "no": "danger"}            # a button's colour goes by the answer on it
# What a message can hold besides text, a caption and a file: (the field, how it reads)
ALSO = {"sticker": lambda s: f"a sticker {s.get('emoji') or ''}".strip(),
        "venue": lambda v: f"a place: {v.get('title')}, {v.get('address')} ({v['location']['latitude']}, {v['location']['longitude']})",
        "location": lambda p: f"a place: {p['latitude']}, {p['longitude']}",
        "contact": lambda c: f"a contact: {c.get('first_name')} {c.get('last_name') or ''} {c.get('phone_number')}".replace("  ", " "),
        "poll": lambda p: f"a poll: {p['question']} ({' / '.join(o['text'] for o in p.get('options', []))})",
        "dice": lambda d: f"{d.get('emoji')} {d.get('value')}"}
FILES = {"voice": (".ogg", True), "audio": (".mp3", True), "video": (".mp4", False), "animation": (".mp4", False),
         "video_note": (".mp4", True), "document": ("", False)}
# Fields that say something about a message and hold nothing that Operator said
ABOUT = {"message_id", "message_thread_id", "from", "sender_chat", "sender_boost_count", "sender_business_bot", "sender_tag", "date", "business_connection_id",
         "chat", "forward_origin", "is_topic_message", "is_automatic_forward", "reply_to_message", "external_reply", "quote", "reply_to_story", "via_bot",
         "edit_date", "has_protected_content", "is_from_offline", "media_group_id", "author_signature", "entities", "link_preview_options", "effect_id",
         "caption_entities", "show_caption_above_media", "has_media_spoiler", "reply_markup", "text", "caption", "photo", "rich_message", *ALSO, *FILES}


class Telegram(Channel):
    name, label = "telegram", "Telegram"
    keys, settings = ("TELEGRAM_BOT_TOKEN",), ("TELEGRAM_CHAT_ID",)

    @property
    def token(self) -> str:
        return self.have["TELEGRAM_BOT_TOKEN"]

    @property
    def chat_id(self) -> str:
        return str(self.have.get("TELEGRAM_CHAT_ID", ""))

    def check(self) -> str:
        if not self.chat_id.isdigit():
            raise Trouble("TELEGRAM_CHAT_ID is not a person's number: the runtime listens only to a private chat, since in a group others could speak for you")
        return f"@{self._call('getMe').get('username')}"

    def _call(self, method: str, within: httpx.Timeout | None = None, **params):
        r = self.client.post(API.format(token=self.token, method=method), json=params, **({"timeout": within} if within else {}))
        return self._answer(method, r)

    @staticmethod
    def _answer(method: str, r):
        data = r.json()
        if data.get("ok"):
            return data["result"]
        code, why = data.get("error_code"), str(data.get("description"))
        if code == 429:
            raise Busy(float((data.get("parameters") or {}).get("retry_after", 3)))
        raise (Refused if code in (400, 403) else Trouble)(f"{method}: {why} (code {code})")

    # ---------------------------------------------------------------- inbound
    def _hear(self, mark):
        got = self._call("getUpdates", httpx.Timeout(WAIT_S + 15.0, connect=15.0), timeout=WAIT_S, allowed_updates=["message", "callback_query"],
                         **({"offset": int(mark)} if mark else {}))
        return [(str(u["update_id"] + 1), u) for u in got]

    def reclaim(self, fault: str) -> str:
        """Telegram gives nothing to a poll while a webhook is set, and whoever has the token can set one."""
        if "webhook" not in fault.lower():
            return ""
        try:
            self._call("deleteWebhook")
            return "Deleted the webhook; messages should come again. If it wasn't yours, somebody else has the bot's token: write /revoke to @BotFather."
        except Exception as e:  # noqa: BLE001
            log.warning("deleteWebhook failed: %s", redacted(str(e)))
            return ""

    def from_operator(self, raw) -> bool:
        tap = raw.get("callback_query")
        m = (tap.get("message") if tap else raw.get("message")) or {}
        chat, sender = m.get("chat") or {}, (tap or m).get("from") or {}
        return chat.get("type") == "private" and str(chat.get("id")) == self.chat_id == str(sender.get("id"))

    def read(self, raw) -> Heard | None:
        tap, m = raw.get("callback_query"), raw.get("message")
        if not self.from_operator(raw):
            if m:
                self.stranger(f"chat {(m.get('chat') or {}).get('id')}")
            return None
        ref = str(raw["update_id"])
        if tap:
            return self._tapped(tap, ref)
        sender = m["from"].get("first_name") or m["from"].get("username") or "Operator"
        text = m.get("text") or m.get("caption") or _plain(m.get("rich_message"))
        media = [self._file(m[k]["file_id"], k, m[k].get("file_name"), ending, spoken) for k, (ending, spoken) in FILES.items()
                 if k in m and not (k == "document" and "animation" in m)]       # Telegram gives an animation twice
        if "photo" in m:
            media.append(self._file(m["photo"][-1]["file_id"], "photo", None, ".jpg", False))
        also = [f"({words(m[k])})" for k, words in ALSO.items() if k in m and not (k == "location" and "venue" in m)]
        if other := sorted(set(m) - ABOUT):                                      # said, rather than dropped without a word
            also.append(f"(a message of a kind the runtime can't read: {', '.join(other)})")
        to = m.get("reply_to_message") or {}
        about = (m.get("quote") or {}).get("text") or to.get("text") or to.get("caption") or _plain(to.get("rich_message"))
        whole = "\n".join(filter(None, [text, *also]))
        who = _forwarded_from(m)
        return Heard(ref=ref, sender=sender, text="" if who else whole, media=media, about=about, order=m.get("message_id"),
                     passed_on=[(who, whole)] if who else [])

    def _tapped(self, tap: dict, ref: str) -> Heard:
        """A button under one of the body's messages. It answers that message and no later one, hence its place in the chat."""
        m = tap["message"]
        for call in (lambda: self._call("answerCallbackQuery", callback_query_id=tap["id"], text=str(tap.get("data"))[:190]),
                     lambda: self._call("editMessageReplyMarkup", chat_id=self.chat_id, message_id=m["message_id"])):
            try:
                call()
            except Exception as e:  # noqa: BLE001 — the answer counts all the same
                log.warning("a button was not put away: %s", redacted(str(e)))
        return Heard(ref=ref, sender=tap["from"].get("first_name") or "Operator", text=str(tap.get("data") or ""), order=m["message_id"] + 1)

    def _file(self, file_id: str, kind: str, name: str | None, ending: str, spoken: bool) -> str:
        def pieces():
            path = self._call("getFile", file_id=file_id)["file_path"]
            return self.download(FILE.format(token=self.token, path=path))
        return self.take_file(kind, pieces, name, ending, spoken)

    # ---------------------------------------------------------------- outbound
    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        rows = [[{"text": a, "callback_data": a, **({"style": LOOKS[a.split()[0]]} if a.split()[0] in LOOKS else {})} for a in answers if len(a.encode()) <= 64]]
        said = self._call("sendMessage", chat_id=self.chat_id, text=piece, link_preview_options={"is_disabled": True},
                          **({"reply_markup": {"inline_keyboard": rows}} if rows[0] else {}))
        return said.get("message_id")

    def typing(self) -> None:
        self._call("sendChatAction", chat_id=self.chat_id, action="typing")

    def send_file(self, path: Path, caption: str = "", kind: str | None = None) -> tuple[bool, str]:
        """`kind` is told from the name's ending, or is one of KINDS. A sticker can also be named by the id that Telegram gave it."""
        if kind == "sticker" and STICKER_ID.fullmatch(str(path)) and not Path(path).is_file():
            try:
                self._call("sendSticker", chat_id=self.chat_id, sticker=str(path))
                return True, "sticker sent"
            except Exception as e:  # noqa: BLE001
                return False, redacted(str(e))
        return super().send_file(path, caption, kind)

    def _put(self, path: Path, caption: str, kind: str) -> None:
        kind = kind or ("photo" if path.suffix.lower() in PHOTO else KIND.get(path.suffix.lower(), "document"))
        if kind not in KINDS:
            raise Refused(f"unknown kind {kind!r}; use one of {', '.join(KINDS)}")
        if kind == "photo" and path.stat().st_size > 10 * 2 ** 20:
            kind = "document"                        # a photo may have 10 MB, a document 50
        method = f"send{kind.capitalize()}"
        with path.open("rb") as fh:
            r = self.client.post(API.format(token=self.token, method=method), files={kind: (path.name, fh)}, timeout=httpx.Timeout(300.0, connect=15.0),
                                 data={"chat_id": self.chat_id, **({"caption": caption[:1000]} if caption and kind != "sticker" else {})})
        self._answer(method, r)


def _forwarded_from(m: dict) -> str:
    """Whose words these are, when Operator only passes them on; "" when they are Operator's."""
    o = m.get("forward_origin")
    if not o:
        return "a bot" if m.get("via_bot") else ""
    who = o.get("sender_user") or o.get("sender_chat") or o.get("chat") or {}
    return str(who.get("title") or who.get("first_name") or o.get("sender_user_name") or "someone")


def _plain(rich) -> str:
    """The words of a message with headings, lists and tables in it: every string under a field that holds text, one block a line."""
    def inline(x) -> str:
        if isinstance(x, list):
            return "".join(map(inline, x))
        if isinstance(x, dict):
            return inline(x.get("text") if x.get("text") is not None else x.get("alternative_text") or "")
        return x if isinstance(x, str) else ""

    def block(x) -> list[str]:
        if isinstance(x, list):
            return [line for y in x for line in block(y)]
        if not isinstance(x, dict):
            return [x] if isinstance(x, str) else []
        cap = x.get("caption")
        own = " ".join(filter(None, (inline(x.get(k)) for k in ("label", "summary", "text")))) + (inline(cap) if cap else "")
        return ([own] if own.strip() else []) + [line for k in ("blocks", "items", "cells", "rows") for line in block(x.get(k) or [])]
    return "\n".join(block((rich or {}).get("blocks") or []))
