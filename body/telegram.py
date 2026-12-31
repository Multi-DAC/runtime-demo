"""Telegram Bot API: long-poll inbound, plain-text outbound, media download. ~150 lines, on purpose."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path

import httpx

from . import paths
from .secrets import redacted

log = logging.getLogger("body.telegram")
API = "https://api.telegram.org/bot{token}/{method}"
FILE = "https://api.telegram.org/file/bot{token}/{path}"
CHUNK = 4000
FAULT_AFTER = 12          # consecutive refused polls (~1 min at the 5 s backoff) before inbound counts as blocked


class Telegram:
    def __init__(self, token: str, chat_id: str, state_dir: Path, media_dir: Path | None = None,
                 whisper_model: str | None = "small"):
        self.token = token
        self.chat_id = str(chat_id)
        self.state_dir = state_dir
        self.media_dir = media_dir
        self.whisper_model = whisper_model
        self.client = httpx.Client(timeout=httpx.Timeout(40.0, connect=15.0))
        self.inbound_fault: str | None = None     # raised once when getUpdates is persistently refused
        self.inbound_ok_again = False             # raised once when polling recovers after a fault
        self._fault_streak = 0
        self._faulted = False
        self.strangers: set[str] = set()

    def from_operator(self, update: dict) -> bool:
        """Whether this is Operator, writing in the private chat with this bot. Anyone can write to a bot, and in a group
        others would speak with Operator's voice: their `ok` would let a change into the body."""
        m = update.get("message") or {}
        chat, sender = m.get("chat") or {}, m.get("from") or {}
        return chat.get("type") == "private" and str(chat.get("id")) == self.chat_id == str(sender.get("id"))

    def _call(self, method: str, **params):
        r = self.client.post(API.format(token=self.token, method=method), json=params)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"{method}: {data.get('description')} (code {data.get('error_code')})")
        return data["result"]

    # ---------------------------------------------------------------- inbound
    def get_updates(self, offset: int | None, timeout: int = 25) -> list[dict]:
        params = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        try:
            r = self.client.post(API.format(token=self.token, method="getUpdates"), json=params,
                                 timeout=httpx.Timeout(timeout + 15.0, connect=15.0))
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            log.warning("getUpdates failed: %s", e)
            self._note_fault(redacted(f"{type(e).__name__}: {e}"))
            time.sleep(5)
            return []
        if not data.get("ok"):
            log.warning("getUpdates not ok: %s", data.get("description"))
            self._note_fault(data.get("description") or "getUpdates not ok")
            time.sleep(5)
            return []
        self._note_healthy()
        return data["result"]

    def _note_fault(self, description: str) -> None:
        """A refused poll is usually transient; a streak of them means nothing can reach us."""
        self._fault_streak += 1
        if self._fault_streak >= FAULT_AFTER and not self._faulted:
            self._faulted = True
            self.inbound_fault = description

    def _note_healthy(self) -> None:
        self._fault_streak = 0
        if self._faulted:
            self._faulted = False
            self.inbound_ok_again = True

    def delete_webhook(self) -> bool:
        """Reclaim inbound: Telegram refuses getUpdates outright while a webhook is set."""
        try:
            self._call("deleteWebhook")
            return True
        except (RuntimeError, httpx.HTTPError, ValueError) as e:
            log.warning("deleteWebhook failed: %s", e)
            return False

    def normalize(self, update: dict) -> dict | None:
        """Turn a raw update into {update_id, message_id, date, sender, chat_id, text, media, forwarded}. None if it is not
        from Operator; then nothing of it is fetched or kept either."""
        m = update.get("message")
        if not m:
            return None
        if not self.from_operator(update):
            who = str((m.get("chat") or {}).get("id"))
            if who not in self.strangers and len(self.strangers) < 1000:       # once each: they may write a great deal
                self.strangers.add(who)
                log.warning("messages from chat %s are ignored: it is not the private chat with TELEGRAM_CHAT_ID", who)
            return None
        chat_id = str(m.get("chat", {}).get("id"))
        sender = (m.get("from") or {}).get("first_name") or (m.get("from") or {}).get("username") or "?"
        text = m.get("text") or m.get("caption") or ""
        media: list[str] = []
        try:
            for key in ("voice", "audio"):
                if key in m:
                    path = self._download(m[key]["file_id"], key, m[key].get("mime_type", "audio/ogg"))
                    transcript = self._hear(path)
                    if transcript:
                        media.append(f"{path} — transcribed: \"{transcript}\"")
                    else:
                        media.append(f"{path} (voice note; transcription unavailable)")
            if "photo" in m:
                media.append(self._download(m["photo"][-1]["file_id"], "photo", "image/jpeg"))
            if "document" in m:
                media.append(self._download(m["document"]["file_id"], "doc", m["document"].get("mime_type", ""),
                                            m["document"].get("file_name")))
            if "video_note" in m:
                media.append(self._download(m["video_note"]["file_id"], "video_note", "video/mp4"))
        except Exception as e:  # noqa: BLE001
            log.warning("media download failed: %s", e)
            media.append(f"[media download failed: {redacted(str(e))}]")
        return {
            "update_id": update["update_id"],
            "message_id": m.get("message_id"),
            "date": datetime.fromtimestamp(m.get("date", time.time())).isoformat(timespec="seconds"),
            "sender": sender,
            "chat_id": chat_id,
            "text": text,
            "media": media,
            "forwarded": _forwarded_from(m),
        }

    def _hear(self, path: str) -> str:
        if not self.whisper_model:
            return ""
        from . import transcribe
        if not transcribe.available():
            return ""
        return transcribe.transcribe(path, size=self.whisper_model)

    def send_audio(self, path: Path, caption: str = "", chat_id: str | None = None) -> tuple[bool, str]:
        """Send an mp3 as an audio message (voice bubbles need ogg/opus; audio files play inline too)."""
        return self.send_file(Path(path), caption=caption, kind="audio", chat_id=chat_id)

    PHOTO_EXT = {".jpg", ".jpeg", ".png"}
    KIND_BY_EXT = {".mp3": "audio", ".m4a": "audio", ".ogg": "voice", ".oga": "voice", ".opus": "voice",
                   ".mp4": "video", ".webp": "sticker", ".tgs": "sticker"}
    METHOD = {"photo": ("sendPhoto", "photo", 10 * 1024 * 1024), "audio": ("sendAudio", "audio", 50 * 1024 * 1024),
              "voice": ("sendVoice", "voice", 50 * 1024 * 1024), "video": ("sendVideo", "video", 50 * 1024 * 1024),
              "document": ("sendDocument", "document", 50 * 1024 * 1024), "sticker": ("sendSticker", "sticker", 50 * 1024 * 1024)}

    def send_file(self, path: Path, caption: str = "", kind: str | None = None,
                  chat_id: str | None = None) -> tuple[bool, str]:
        """Send any file within Telegram's limits, choosing the method from the extension unless told."""
        chat_id = chat_id or self.chat_id
        path = Path(path)
        if not path.is_file():
            return False, f"no such file: {path}"
        if any(f.exists() and path.samefile(f) for f in paths.with_keys()):
            return False, "that file holds the body's keys, or its settings; it is not sent anywhere"
        ext = path.suffix.lower()
        kind = (kind or "").strip().lower() or ("photo" if ext in self.PHOTO_EXT else self.KIND_BY_EXT.get(ext, "document"))
        if kind not in self.METHOD:
            return False, f"unknown kind {kind!r}; use photo, audio, voice, video, document, or sticker"
        method, field, cap = self.METHOD[kind]
        size = path.stat().st_size
        if size > cap:
            return False, f"{path.name} is {size / 1024 / 1024:.1f} MB; Telegram's limit for {kind} is {cap // 1024 // 1024} MB"
        data = {"chat_id": chat_id}
        if kind != "sticker" and caption:
            data["caption"] = caption[:1000]
        if kind == "audio":
            data["title"] = "Agent"
        try:
            with path.open("rb") as fh:
                r = self.client.post(API.format(token=self.token, method=method), data=data,
                                     files={field: (path.name, fh)}, timeout=httpx.Timeout(300.0, connect=15.0))
            resp = r.json()
        except (httpx.HTTPError, ValueError, OSError) as e:
            return False, redacted(str(e))
        if resp.get("ok"):
            return True, f"{kind} sent ({path.name}, {size / 1024:.0f} KB)"
        return False, f"{method}: {resp.get('description')}"

    def send_sticker(self, sticker: str, chat_id: str | None = None) -> tuple[bool, str]:
        """A Telegram sticker file_id, or a local .webp/.tgs path."""
        p = Path(sticker)
        if p.is_file():
            return self.send_file(p, kind="sticker", chat_id=chat_id)
        try:
            self._call("sendSticker", chat_id=chat_id or self.chat_id, sticker=sticker)
            return True, "sticker sent"
        except Exception as e:  # noqa: BLE001
            return False, redacted(str(e))

    DOWNLOAD_TRIES = 4

    def _download(self, file_id: str, kind: str, mime: str, name: str | None = None) -> str:
        """The link to api.telegram.org stalls for tens of seconds now and then;
        sendMessage rides those out with retries, so a download gets the same."""
        for attempt in range(self.DOWNLOAD_TRIES):
            try:
                return self._download_once(file_id, kind, mime, name)
            except (httpx.HTTPError, RuntimeError, ValueError, OSError) as e:
                if attempt == self.DOWNLOAD_TRIES - 1:
                    raise
                log.warning("media download attempt %d failed: %s", attempt + 1, e)
                time.sleep(2 * (attempt + 1))

    def _download_once(self, file_id: str, kind: str, mime: str, name: str | None) -> str:
        info = self._call("getFile", file_id=file_id)
        path = info["file_path"]
        ext = Path(path).suffix or {"image/jpeg": ".jpg", "audio/ogg": ".ogg", "video/mp4": ".mp4"}.get(mime, "")
        day = datetime.now().strftime("%Y-%m-%d")
        dest_dir = (self.media_dir or self.state_dir / "media") / day
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%H%M%S")
        dest = _free(dest_dir / (_file_name(name) or f"{kind}_{stamp}{ext}"))
        with self.client.stream("GET", FILE.format(token=self.token, path=path)) as r:
            r.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in r.iter_bytes():
                    fh.write(chunk)
        return str(dest)

    # ---------------------------------------------------------------- outbound
    def send(self, text: str, chat_id: str | None = None, voice: bool = False,
             voice_dir: Path | None = None, voice_name: str = "en-GB-RyanNeural") -> tuple[bool, str]:
        """Plain text, chunked; optionally followed by the same words spoken in Agent's voice.
        Returns (ok, detail). Never raises."""
        ok, detail = self._send_text(text, chat_id)
        if ok and voice:
            detail += self.speak(text, chat_id, voice_dir, voice_name)
        return ok, detail

    def speak(self, text: str, chat_id: str | None = None, voice_dir: Path | None = None,
              voice_name: str = "en-GB-RyanNeural") -> str:
        """The same words in Agent's voice. Returns what became of it. Never raises."""
        try:
            from .voice import speech_text, synthesize
            spoken = speech_text(text)
            if not spoken:
                return ""
            path = synthesize(spoken, voice_dir or self.state_dir / "voice-out", voice_name)
            ok, detail = self.send_audio(path, caption="", chat_id=chat_id)
            return " + voice" if ok else f" (voice failed: {detail})"
        except Exception as e:  # noqa: BLE001
            log.warning("voice rendering failed: %s", e)
            return f" (voice failed: {e})"

    def tell(self, text: str) -> int | None:
        """Send Operator something that counts only if it has arrived: the number of the message in the chat, or None."""
        ok, _, number = self._deliver(text, self.chat_id)
        return number if ok else None

    def _send_text(self, text: str, chat_id: str | None = None) -> tuple[bool, str]:
        return self._deliver(text, chat_id)[:2]

    def _deliver(self, text: str, chat_id: str | None = None) -> tuple[bool, str, int | None]:
        """(whether it went, what to say of that, the number of its last piece when Telegram has confirmed them all)."""
        chat_id = chat_id or self.chat_id
        text = (text or "").strip()
        if not text:
            return False, "empty message", None
        sent, number, sure = 0, None, True
        for piece in _chunks(text):
            for attempt in range(4):
                try:
                    r = self.client.post(API.format(token=self.token, method="sendMessage"),
                                         json={"chat_id": chat_id, "text": piece,
                                               "disable_web_page_preview": True})
                    data = r.json()
                except httpx.ReadTimeout as e:
                    # The request went out whole; Telegram usually delivered it and only the reply was slow.
                    # A retry here can send the same message twice.
                    # Count it as sent rather than risk a duplicate.
                    log.warning("sendMessage attempt %d: reply timed out after the request was sent (%s); "
                                "counted as delivered, not retried", attempt + 1, e)
                    sent, sure = sent + 1, False
                    break
                except (httpx.HTTPError, ValueError) as e:
                    log.warning("sendMessage attempt %d failed: %s", attempt + 1, e)
                    time.sleep(2 * (attempt + 1))
                    continue
                if data.get("ok"):
                    sent, number = sent + 1, (data.get("result") or {}).get("message_id")
                    break
                if data.get("error_code") == 429:
                    time.sleep(int(data.get("parameters", {}).get("retry_after", 3)) + 1)
                    continue
                log.warning("NOT sent to %s: %s (after %d chunk(s))", chat_id, data.get("description"), sent)
                return False, f"{data.get('description')} (after {sent} chunk(s))", None
            else:
                log.warning("NOT sent to %s: gave up after retries (after %d chunk(s))", chat_id, sent)
                return False, f"gave up after retries (after {sent} chunk(s))", None
        # The record of what the body said to Operator lives here and nowhere else.
        log.info("sent to %s: %d chunk(s): %s", chat_id, sent, text[:120].replace("\n", " "))
        return True, f"{sent} message(s)", number if sure else None


def _file_name(sent: str | None) -> str:
    """The name a file came with, as one that is safe to give it: no folders, nothing a system reads as something else."""
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", re.split(r"[\\/]", sent or "")[-1]).strip(". ")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = f"_{name}"
    stem, dot, ending = name.rpartition(".")
    return f"{stem[:100]}.{ending[:15]}" if dot and stem else name[:115]


def _free(p: Path) -> Path:
    """This path, or the next that no file has: two photos can come in one second, and two files can have one name."""
    n, out = 2, p
    while out.exists():
        out, n = p.with_name(f"{p.stem}_{n}{p.suffix}"), n + 1
    return out


def _forwarded_from(m: dict) -> str:
    """Whose words these are, when Operator only passes them on; "" when they are Operator's."""
    o = m.get("forward_origin")
    if not o:
        return "a bot" if m.get("via_bot") else ""
    who = o.get("sender_user") or o.get("sender_chat") or o.get("chat") or {}
    return " ".join(str(who.get("title") or who.get("first_name") or o.get("sender_user_name") or "someone").split())[:60]


def _chunks(text: str, cap: int = CHUNK) -> list[str]:
    if len(text) <= cap:
        return [text]
    out, buf = [], ""
    for para in text.split("\n\n"):
        if len(buf) + len(para) + 2 > cap and buf:
            out.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}" if buf else para
        while len(buf) > cap:
            cut = buf.rfind("\n", 0, cap)
            cut = cut if cut > cap // 2 else cap
            out.append(buf[:cut])
            buf = buf[cut:].lstrip("\n")
    if buf:
        out.append(buf)
    return out
