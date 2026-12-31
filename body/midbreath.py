"""Operator's messages reach a breath that is already running.

A message that arrives mid-breath would otherwise wait for the breath to end, and a breath can last an hour. Claude
Code reads a second user message between two tool calls when its input is a stream, so the body holds that stream open
and passes the message in.

What counts as answered is measured, never assumed:
  - the CLI echoes each message at the moment the mind reads it (--replay-user-messages); until then it is unread;
  - in a reply to Operator, the final text is delivered, so it answers everything read before it;
  - in a drive, the final text goes to the log only, so a message is answered when a send_telegram or send_voice
    that came after the reading reports it was sent.
Anything read but not answered, or never read, stays in the inbox and opens its own breath as it always did. A
message can therefore be answered late, but not lost.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import dataclass, field

ANSWERING_TOOLS = ("mcp__agent__send_telegram", "mcp__agent__send_voice")
SENT = re.compile(r'\W*(?:result\W+)?Sent\b')      # how both tools begin when it went; anything else leaves it unanswered

IN_A_DRIVE = ("(This reached you mid-breath. Your final text in this breath goes to the log, not to Operator, so answer "
              "him with send_telegram now, then carry on with what you were doing unless he asks for something else. If "
              "you send nothing, the message comes back as its own breath when this one ends.)")
IN_A_REPLY = ("(This reached you while you were answering him. Your final text goes to him and is the answer to this "
              "message too. If the work still has long to run, send him a short word with send_telegram first.)")


def user_line(text: str, uid: str) -> bytes:
    """One message in the CLI's stream-json input. json.dumps keeps it on one line whatever the text holds."""
    return (json.dumps({"type": "user", "uuid": uid,
                        "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n").encode("utf-8")


@dataclass
class Note:
    ids: list[int]
    text: str
    uuid: str = field(default_factory=lambda: str(uuid.uuid4()))
    read: bool = False
    answered: bool = False


class Mail:
    """What one breath has been handed of Operator's messages. The breath's own thread calls everything here except
    `unread`, which the poller asks before it tells Operator the body is busy."""

    def __init__(self, kind: str, in_hand: list[int], fetch, compose, answered):
        self.kind = kind
        self.fetch, self.compose, self.on_answered = fetch, compose, answered
        self.in_hand = set(in_hand)      # the messages this breath was opened to answer
        self.notes: list[Note] = []
        self.by_final: list[int] = []    # read before a good final text; in a reply, that text answers them
        self._sends: set[str] = set()    # tool calls that would answer him, waiting for their result
        self.arrived = threading.Event()  # set by the poller; also set at the start, for one that slipped in between
        self.arrived.set()

    # ---- the breath's side
    def take(self) -> Note | None:
        """New messages as one note, or None. A burst still landing is left for the next look."""
        if not self.arrived.is_set():
            return None
        self.arrived.clear()
        known = self.in_hand | {i for n in self.notes for i in n.ids}
        rows, settled = self.fetch(known)
        if rows and not settled:
            self.arrived.set()
            return None
        if not rows:
            return None
        text = self.compose(rows, IN_A_REPLY if self.kind == "telegram" else IN_A_DRIVE)
        note = Note(ids=[r["update_id"] for r in rows], text=text)
        self.notes.append(note)
        return note

    def saw(self, uid: str) -> None:
        for n in self.notes:
            if n.uuid == uid:
                n.read = True

    def _settle(self, how: str) -> None:
        done = [n for n in self.notes if n.read and not n.answered]
        for n in done:
            n.answered = True
        if done:
            self.on_answered([i for n in done for i in n.ids], how)

    def tool_called(self, tool_id: str, name: str) -> None:
        if name in ANSWERING_TOOLS and any(n.read and not n.answered for n in self.notes):
            self._sends.add(tool_id)

    def tool_returned(self, tool_id: str, text: str, is_error: bool) -> None:
        if tool_id in self._sends:
            self._sends.discard(tool_id)
            if not is_error and SENT.match(text):
                self._settle("sent mid-breath")

    def wrote_final(self) -> None:
        if self.kind == "telegram":
            for n in self.notes:
                if n.read and not n.answered:
                    n.answered = True
                    self.by_final += n.ids

    # ---- the body's side
    def left_over(self) -> dict[int, bool]:
        """Handed over and not answered: {update_id: whether it was read}."""
        return {i: n.read for n in self.notes if not n.answered for i in n.ids}

    def unread(self, update_id: int) -> bool:
        return not any(n.read and update_id in n.ids for n in self.notes)

    def start_again(self) -> None:
        """The breath is being run a second time (the fallback mind after a cap): whatever was not answered is
        offered to it afresh."""
        self.notes = [n for n in self.notes if n.answered and not set(n.ids) & set(self.by_final)]
        self.by_final = []
        self._sends.clear()
        self.arrived.set()
