"""The events of a turn as Claude Code prints them, one JSON object a line, which others print too: `assistant` and `user`
messages with their content blocks, then a `result`. body/direct/loop.py writes the same form, for this reader."""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from ..midbreath import Mail
from ..usage import note_meter
from .base import BreathError, Engine, Result, Talk, Turn, local, tool_line

log = logging.getLogger("body.session")
SILENT_S = 300            # a streamed breath that has printed nothing at all by now is not going to


class StreamFailed(BreathError):
    """The streamed CLI ended or went silent before the mind did anything, so running the breath again repeats nothing."""


def user_line(text: str, uid: str) -> bytes:
    """One message in the CLI's stream-json input. json.dumps keeps it on one line whatever the text holds."""
    return (json.dumps({"type": "user", "uuid": uid,
                        "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n").encode("utf-8")


def converse(engine: Engine, args: list[str], t: Turn, env: dict, *, opening: bytes | None = None, cwd: Path | None = None,
             stays_open: bool = True) -> Result:
    """The turn with its input held open. One thread owns the stream: it reads the CLI's events, and between them
    hands over anything new from Operator. The input is closed at the first result; a message written just before
    that is still read by the CLI and gets a turn, and a result, of its own. `opening` is what goes in first, when that
    is not the prompt as a message; without `stays_open` the input is closed after it."""
    mail = t.mail if stays_open and t.mail is not None else Mail("", [], lambda known: ([], True), None, None)
    talk = Talk(engine, args, cwd or engine.cfg.home, env, t.timeout)
    heard, last_look = Heard(engine.cfg.state_dir), time.monotonic()
    try:
        is_open = talk.write(user_line(t.prompt, str(uuid.uuid4())) if opening is None else opening)
        if not stays_open:
            talk.close()
            is_open = False
        for line in talk.lines():
            if line:
                heard.line(line, mail)
                if is_open and heard.results:
                    talk.close()
                    is_open = False
            if not heard.lines and talk.age > SILENT_S:
                raise StreamFailed(f"nothing printed in {SILENT_S}s")
            if is_open and time.monotonic() - last_look >= 1:
                last_look = time.monotonic()
                try:
                    note = mail.take()
                    if note:
                        log.info("message(s) %s handed to the running breath", note.ids)
                        is_open = talk.write(user_line(note.text, note.uuid))
                except Exception:  # noqa: BLE001 — the inbox must never end a breath; the message waits instead
                    log.exception("could not hand a message to the running breath")
        code, err = talk.end()
    except BaseException as e:
        talk.kill()
        e.began = bool(heard.models)
        raise
    res = heard.result(engine, code, err, asked=t.mind, sid=t.session)
    res.also_answered = list(mail.by_final)
    return res


def read_transcript(path: Path) -> Iterator[tuple[datetime, str, str]]:
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("type") not in ("assistant", "user") or obj.get("isSidechain"):
                continue
            ts = local(obj.get("timestamp", ""))
            if not ts:
                continue
            for block in (obj.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if obj["type"] == "user":                    # what was written to the mind is in the daily log; here only what went wrong
                    if block.get("type") == "tool_result" and block.get("is_error"):
                        yield ts, "tool (failed)", wrong(block.get("content"))
                    continue
                kind = block.get("type")
                if kind == "text" and block.get("text", "").strip():
                    yield ts, "Agent", block["text"].strip()
                elif kind == "thinking" and block.get("thinking", "").strip():      # usually only a signature is kept
                    yield ts, "Agent (thinking)", block["thinking"].strip()
                elif kind == "tool_use":
                    yield ts, "tool", tool_line(block.get("name", "?"), block.get("input") or {})


def wrong(said) -> str:
    """Of a failure, its beginning and its end: an exit code stands in the one, and the error itself mostly in the other."""
    if isinstance(said, list):
        said = " ".join(str(b.get("text") or "") for b in said if isinstance(b, dict))
    said = " ".join(str(said or "").split())
    return said if len(said) <= 240 else f"{said[:80]} … {said[-150:]}"


def is_error(data: dict) -> bool:
    return bool(data.get("is_error")) or data.get("subtype") not in (None, "success")


def join(texts: list) -> str:
    return "\n\n".join(t.strip() for t in texts if isinstance(t, str) and t.strip())


def result(data: dict, *, text: str, sid: str, model: str, models: list[str], **more) -> Result:
    return Result(**{"text": text, "ok": True, "session_id": data.get("session_id") or sid, "model": model, "models": models,
                     "usage": data.get("usage") or {}, "cost_usd": float(data.get("total_cost_usd") or 0),
                     "turns": int(data.get("num_turns") or 0), "raw": data,
                     "signin_ends": data.get("credential_expires_at"), **more})


def _week(ev: dict) -> tuple[float, float | None, str | None] | None:
    """(percent of the week used, when it resets, status) from a `rate_limit_event`, or None when it does not say."""
    info = ev.get("rate_limit_info") or {}
    week = (info.get("unifiedWindows") or {}).get("seven_day") or {}
    if not isinstance(week.get("utilization"), (int, float)):
        return None
    return round(week["utilization"] * 100, 1), week.get("resetsAt") or week.get("resets_at"), week.get("status") or info.get("status")


class Heard:
    """What a streamed breath has said so far. The transcript passes through here, so nothing in it but the CLI's own
    results and stderr is ever searched for "usage limit" or "session not found": the breath may be reading this file."""

    def __init__(self, state_dir: Path | None = None):
        self.state_dir = state_dir
        self.lines = 0
        self.began = False                 # the mind has written something: the breath may not be run again
        self.results: list[dict] = []
        self.good: list[str] = []
        self.failure: str | None = None
        self.models: list[str] = []
        self.usage: dict = {}
        self.context: int | None = None

    def line(self, raw: bytes, mail: Mail) -> None:
        self.lines += 1
        try:
            ev = json.loads(raw)
            self._event(ev, mail)
        except Exception as e:  # noqa: BLE001 — a line this body cannot read must not end the breath that printed it
            log.warning("unread line from the breath (%s): %s", type(e).__name__, raw[:200])

    def _event(self, ev: dict, mail: Mail) -> None:
        kind = ev.get("type")
        if kind == "result":
            self._take_result(ev, mail)
            return
        if kind == "error" and not ev.get("message", {}) == {}:      # how Grok Build ends a run that failed before its first word
            self.failure = str(ev["message"])
            return
        if kind == "rate_limit_event" and self.state_dir:
            week = _week(ev)
            if week:
                note_meter(self.state_dir, *week)
            return
        if kind not in ("assistant", "user") or ev.get("parent_tool_use_id"):
            return                                             # a subagent's words are not the breath's
        msg = ev.get("message") or {}
        blocks = msg.get("content")
        blocks = [b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
        if kind == "assistant":
            self.began = True
            m = msg.get("model")
            if m and not m.startswith("<"):
                if m not in self.models:
                    self.models.append(m)
                u = msg.get("usage") or {}
                self.context = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                                "cache_creation_input_tokens")) or self.context
            for b in blocks:
                if b.get("type") == "tool_use":
                    mail.tool_called(str(b.get("id")), str(b.get("name")))
        else:
            if ev.get("isReplay") and ev.get("uuid"):
                mail.saw(ev["uuid"])
            for b in blocks:
                if b.get("type") == "tool_result":
                    c = b.get("content")
                    if isinstance(c, list):
                        c = " ".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
                    mail.tool_returned(str(b.get("tool_use_id")), str(c or ""), bool(b.get("is_error")))

    def _take_result(self, ev: dict, mail: Mail) -> None:
        self.results.append(ev)
        for k, v in (ev.get("usage") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                self.usage[k] = self.usage.get(k, 0) + v
        text = ev.get("result") or ""
        if is_error(ev):
            why = ev.get("error")                              # Qwen Code: {"message": ...}
            self.failure = (text or "; ".join(map(str, ev.get("errors") or []))
                            or str(why.get("message") or "" if isinstance(why, dict) else why or ""))
            return
        if text.strip():
            self.good.append(text)
            mail.wrote_final()

    def result(self, engine: Engine, code: int, err: str, asked: str, sid: str) -> Result:
        if not self.good and (self.failure is not None or not self.results):
            said = f"{self.failure or ''}\n{err}"
            lost = engine.lost(said)
            if lost:
                raise lost
            # stderr is asked only when the CLI gave no reason: a tool server's own "failed to authenticate" lands there
            why = engine.failure(self.failure or err, f"{engine.name} exit {code}: {said.strip()[-600:] or 'no reason given'}")
            why.began = bool(self.models)
            if type(why) is not BreathError:
                raise why
            if not self.began and self.failure is None:
                raise StreamFailed(f"exit {code}: {err[-300:].strip() or 'no output'}")
            raise why
        if self.failure is not None:
            log.warning("a later turn of the breath failed after a good answer: %s", self.failure[:300])
        return result(self.results[-1], text=join(self.good), sid=sid, model=self.models[-1] if self.models else asked,
                       models=self.models, usage=self.usage, context=self.context,
                       cost_usd=max(float(r.get("total_cost_usd") or 0) for r in self.results),
                       turns=sum(int(r.get("num_turns") or 0) for r in self.results))
