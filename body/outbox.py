"""Every reply on its way to Operator, kept until a channel has taken it.

A reply whose send failed must not be marked answered and only logged: Operator would never get it. So a reply is
put here first, then its message is marked answered, then it is sent: whatever breaks in between, it is still here. The
body's own word that a message was given up goes this way too."""
from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

from .store import Kept
from .channels.base import SENT, chunks

log = logging.getLogger("body.outbox")
WAITS = (1, 2, 5, 10)      # minutes between tries; the last repeats
REFUSALS = 3               # the service answered and said no this many times: it will not change its mind
_REFUSED = re.compile(r"^refused:")


class Outbox:
    def __init__(self, state_dir: Path):
        self.file = Kept(state_dir / "unsent.json", [])

    @property
    def items(self) -> list[dict]:
        return self.file.data

    def add(self, text: str, now: datetime, notice: bool = False, to: str = "") -> None:
        """`notice`: the body's own line, not Agent's reply. `to`: the channel it answers on, "" for the usual one."""
        self.items.append({"text": text.strip(), "to": to, "written": now.isoformat(timespec="minutes"), "tries": 0, "refused": 0,
                           "next": now.isoformat(timespec="seconds"), "notice": notice})
        self.file.save()

    def flush(self, channels, now: datetime, at_once: bool = False) -> Iterator[tuple[str, dict]]:
        """Send what is due, oldest first. A reply that the service itself refuses does not hold
        up the ones after it; when nothing can be reached the rest wait. Gives ("sent" | "kept" | "refused", item) for
        each, once it is written down."""
        for it in list(self.items):
            if not at_once and it["next"] > now.isoformat(timespec="seconds"):
                continue
            text = it["text"]
            if it["tries"]:
                text = f"(Written {it['written'][11:16]}; it could not be sent until now.)\n\n{text}"
            try:
                ok, detail = channels.send(text, it.get("to", ""))
                refused = bool(_REFUSED.match(detail))
            except Exception as e:  # noqa: BLE001
                log.exception("sending a reply broke")
                ok, detail, refused = False, repr(e), True
            it["tries"] += 1
            if not ok:
                m = SENT.search(detail)
                if hasattr(detail, "rest"):        # it broke off on the channel that stood in, whose pieces may be shorter
                    it["text"] = detail.rest
                elif m and int(m.group(1)):        # a long reply goes in pieces, and the first ones arrived
                    it["text"] = "\n\n".join(chunks(text, channels.limit(it.get("to", "")))[int(m.group(1)):])
                it["refused"] += int(refused)
                it["why"] = detail
                it["next"] = (now + timedelta(minutes=WAITS[min(it["tries"], len(WAITS)) - 1])).isoformat(timespec="seconds")
            how = "sent" if ok or not it["text"] else "refused" if it["refused"] >= REFUSALS else "kept"
            if how != "kept":
                self.items.remove(it)
            self.file.save()
            yield how, it
            if not ok and not refused:
                break
