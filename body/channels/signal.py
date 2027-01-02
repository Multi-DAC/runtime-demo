"""Signal, through signal-cli (https://github.com/AsamK/signal-cli), which holds the agent's own Signal account and runs beside the body:

    signal-cli -a +1555… daemon --http 127.0.0.1:8080 --receive-mode manual

It asks nobody for a password, so it may be reached from this computer only. It gives each message once; what came is on
disk here before the body does anything with it."""
from __future__ import annotations

import base64
import mimetypes
from itertools import count
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .base import Channel, Heard, Refused, Spool, Trouble

WAIT_S = 20
HERE = {"127.0.0.1", "localhost", "::1"}


class Signal(Channel):
    name, label = "signal", "Signal"
    settings, optional = ("SIGNAL_API", "SIGNAL_OPERATOR"), ("SIGNAL_ACCOUNT",)
    limit = 6000
    how = ("Install signal-cli, register a number of its own for the agent or link it, and let it run beside the runtime:\n"
           "    signal-cli -a <the agent's number> daemon --http 127.0.0.1:8080 --receive-mode manual")
    asks = {"SIGNAL_API": "Where it listens (http://127.0.0.1:8080)", "SIGNAL_OPERATOR": "Your own number (+…), or your Signal ID (a long code with dashes)"}

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.numbers = count(1)
        self.spool = Spool(self.state_dir / "signal_heard.json")

    def _call(self, method: str, within: float = 60.0, **params):
        if urlsplit(self.have["SIGNAL_API"]).hostname not in HERE:
            raise Trouble("SIGNAL_API must be on this computer: signal-cli asks nobody for a password, and whoever reaches it can write as you")
        account = {"account": self.have["SIGNAL_ACCOUNT"]} if self.have.get("SIGNAL_ACCOUNT") else {}
        got = self.ask("POST", self.have["SIGNAL_API"].rstrip("/") + "/api/v1/rpc", timeout=httpx.Timeout(within, connect=10.0),
                       json={"jsonrpc": "2.0", "id": next(self.numbers), "method": method, "params": {**account, **params}})
        if e := got.get("error"):
            raise (Refused if e.get("code") == -1 else Trouble)(f"{method}: {e.get('message')}")       # -1: signal-cli's own "that can't be done"
        return got.get("result")

    def check(self) -> str:
        return f"signal-cli {(self._call('version') or {}).get('version', '')}".strip()

    # ---------------------------------------------------------------- inbound
    def _hear(self, mark):
        if waiting := self.spool.after(mark):
            return waiting
        got = self._call("receive", WAIT_S + 30.0, timeout=WAIT_S, maxMessages=50) or []
        self.spool.add([m for m in got if self._is_message(m)])          # nothing of a stranger's comes onto the disk here
        return self.spool.after(mark)

    def _is_message(self, raw) -> bool:
        e = raw.get("envelope") or {}
        if not (said := e.get("dataMessage")) or said.get("groupInfo"):  # a receipt, somebody typing, a group
            return False
        if not self.from_operator(raw):
            self.stranger(str(e.get("sourceNumber") or e.get("sourceUuid")))
            return False
        return True

    def from_operator(self, raw) -> bool:
        e = raw.get("envelope") or {}
        return self.have["SIGNAL_OPERATOR"].lower() in {str(e.get(k)).lower() for k in ("sourceNumber", "sourceUuid") if e.get(k)}

    def read(self, raw) -> Heard | None:
        if not self._is_message(raw):
            return None
        e = raw["envelope"]
        m = e["dataMessage"]
        if m.get("reaction"):
            text = "" if m["reaction"].get("isRemove") else f"({m['reaction'].get('emoji')} to a message)"
        else:
            text = "\n".join(filter(None, [m.get("message"), "(a sticker)" if m.get("sticker") else ""]))
            if not text and not m.get("attachments"):
                text = "(a message of a kind the runtime can't read)"
        media = [self._file(a) for a in m.get("attachments") or []]
        return Heard(ref=f"{m.get('timestamp') or e.get('timestamp')}", sender=e.get("sourceName") or "Operator", text=text, media=media,
                     about=(m.get("quote") or {}).get("text") or "", order=e.get("serverReceivedTimestamp") or e.get("timestamp"))

    def _file(self, a: dict) -> str:
        def pieces():
            got = self._call("getAttachment", 300.0, id=a["id"], recipient=self.have["SIGNAL_OPERATOR"])
            yield base64.b64decode(got["data"] if isinstance(got, dict) else got)
        mime = str(a.get("contentType"))
        return self.take_file("file", pieces, a.get("filename"), mimetypes.guess_extension(mime) or "", spoken=bool(a.get("isVoiceNote")) or mime.startswith("audio/"))

    # ---------------------------------------------------------------- outbound
    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        return self._send(message=piece)

    def _send(self, **what) -> int | None:
        got = self._call("send", 300.0 if "attachments" in what else 60.0, recipient=[self.have["SIGNAL_OPERATOR"]], **what) or {}
        if bad := [r.get("type") for r in got.get("results") or [] if r.get("type") not in (None, "SUCCESS")]:
            raise Refused(f"send: {', '.join(map(str, bad))}")
        return got.get("timestamp")

    def typing(self) -> None:
        self._call("sendTyping", recipient=[self.have["SIGNAL_OPERATOR"]])

    def _put(self, path: Path, caption: str, kind: str) -> None:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = base64.b64encode(path.read_bytes()).decode()
        self._send(attachments=[f"data:{mime};filename={path.name.replace(';', '_').replace(',', '_')};base64,{data}"], **({"message": caption} if caption else {}))
