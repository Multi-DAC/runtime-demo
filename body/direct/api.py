"""One question to a model and its whole answer, over HTTP, in either of the two forms in use (providers.py).

Inside, a conversation is a list of rows in Anthropic's shape: a role and blocks of text, tool_use and tool_result. The
`chat` form is made from it here. A picture is a block of our own, with the path of a copy, and goes out in the form that the service takes. What a model sent along that only its maker can read (signatures, encrypted reasoning) is
kept with the row and handed back unchanged, to the same mind only: several refuse to go on without it."""
from __future__ import annotations

import asyncio
import base64
import json
import random
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from . import providers

WAITS = (2, 6, 15, 40)           # seconds before each new try of a request that failed on its way
PATIENCE_S = 90                  # a limit that lifts sooner than this is waited for; a longer one is a usage cap
TOO_LONG = re.compile(r"context.{0,30}(length|window|size|limit)|(prompt|input|request).{0,30}too (long|large)|too many (input )?tokens|"
                      r"maximum.{0,40}tokens|exceeds?.{0,40}(context|tokens?)", re.I)
SPENT = re.compile(r"insufficient_quota|billing|credit|balance|quota|payment", re.I)
KEEP = ("reasoning_content", "reasoning", "reasoning_details")       # of a chat answer, besides its text and its calls


class ApiError(Exception):
    """kind: cap, network, service, signin, toolong, unsigned (its own thinking no longer fits the conversation) or other."""

    def __init__(self, kind: str, text: str, wait: float = 0):
        super().__init__(text)
        self.kind, self.wait = kind, wait


@dataclass
class Answer:
    blocks: list[dict] = field(default_factory=list)
    stop: str = ""                                       # end, tools, length or refused
    model: str = ""
    usage: dict = field(default_factory=dict)            # in Claude Code's names, as body/engines/stream.py reads them
    wire: dict = field(default_factory=dict)             # the chat message as it came, for the same mind

    @property
    def calls(self) -> list[dict]:
        return [b for b in self.blocks if b.get("type") == "tool_use"]

    @property
    def text(self) -> str:
        return "\n\n".join(b["text"].strip() for b in self.blocks if b.get("type") == "text" and b["text"].strip())


class Api:
    def __init__(self, provider: providers.Provider, address: str, secret: str, mind: str, effort: str, wire: str = "",
                 max_output: int = 0, leaves_out: list[str] | None = None, tries: int = len(WAITS)):
        self.p, self.mind, self.effort, self.max_output = provider, mind, effort, max_output
        self.wire = wire or provider.wire
        self.address = address + ("/messages" if self.wire == "messages" else "/chat/completions")
        self.waits = WAITS[:tries]
        self.leaves_out = set(leaves_out or [])         # what this server has refused before
        self.looking: set[str] = set()                  # the pictures that are new in this question
        self.spoiled: dict[str, str] = {}               # those that it would not take, and why
        self.client = httpx.AsyncClient(headers=providers.headers(self.wire, secret), follow_redirects=False,
                                        timeout=httpx.Timeout(900 if provider.local else 300, connect=15))

    async def ask(self, system: str, tools: list[dict], rows: list[dict]) -> Answer:
        """The answer, or an ApiError. A try that broke off is made again; nothing of it had been used."""
        tries = 0
        while True:
            try:
                return await self._once(system, tools, rows)
            except httpx.HTTPError as e:
                err = ApiError("network", f"{self.p.title} can't be reached ({type(e).__name__}: {e})")
            except ValueError as e:
                err = ApiError("service", f"{self.p.title} sent something that can't be read ({e})")
            except ApiError as e:
                err = e
                if e.kind == "other" and self._give_way(str(e)):
                    continue
            if err.kind not in ("network", "service") and not (err.kind == "cap" and 0 < err.wait <= PATIENCE_S) or tries >= len(self.waits):
                raise err
            await asyncio.sleep(max(err.wait, self.waits[tries] * random.uniform(0.8, 1.2)))
            tries += 1

    # ---------------------------------------------------------------- the request
    def body(self, system: str, tools: list[dict], rows: list[dict]) -> dict:
        out = self.leaves_out
        self.looking = {b["path"] for b in rows[-1]["content"] if b.get("type") == "picture"} if rows else set()
        if self.wire == "messages":
            mark = {} if "cache_control" in out else {"cache_control": {"type": "ephemeral", "ttl": "1h"}}   # breaths are minutes apart
            b = {"model": self.mind, "max_tokens": self.max_output or 64000, "stream": True, **mark,
                 "system": [{"type": "text", "text": system, **mark}],
                 "messages": [{"role": r["role"], "content": self._readable(r)} for r in rows]}
            if tools:
                b["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools]
            if "thinking" not in out:
                b["thinking"] = {"type": "adaptive"}
            if self.effort and "output_config" not in out:
                b["output_config"] = {"effort": self.effort}
            return b
        b = {"model": self.mind, "stream": True, "messages": [{"role": "system", "content": system}, *self._chat(rows)]}
        if "stream_options" not in out:
            b["stream_options"] = {"include_usage": True}
        if tools:
            b["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["schema"]}}
                          for t in tools]
        if self.max_output:
            b["max_tokens" if "max_completion_tokens" in out else "max_completion_tokens"] = self.max_output
        if self.effort and "reasoning_effort" not in out:
            level = "high" if self.effort in ("xhigh", "max") and "reasoning_effort above high" in out else self.effort
            b.update({"reasoning": {"effort": level}} if self.p.name == "openrouter" else {"reasoning_effort": level})
        return b

    def _picture(self, b: dict) -> tuple[str, str] | str:
        """(its kind, itself in base64), or what is said in its place."""
        if "image" in self.leaves_out:
            return "(A picture, and this mind can't see any. Find out in another way what is on it.)"
        if b["path"] in self.spoiled:
            return f"(A picture that the service would not take: {self.spoiled[b['path']]})"
        try:
            return b["media_type"], base64.b64encode(Path(b["path"]).read_bytes()).decode()
        except OSError:
            return "(A picture that is not kept any more.)"

    def _image(self, b: dict) -> dict:
        p = self._picture(b)
        return {"type": "text", "text": p} if isinstance(p, str) else {"type": "image", "source": {"type": "base64", "media_type": p[0], "data": p[1]}}

    def _readable(self, row: dict) -> list[dict]:
        """A row for the messages form. Thinking goes back as it came, but only from there: it is signed."""
        return [self._image(b) if b.get("type") == "picture" else b for b in row["content"] if b.get("type") not in ("thinking", "redacted_thinking") or not row.get("unsigned")] \
            or [{"type": "text", "text": "(nothing)"}]

    def _chat(self, rows: list[dict]) -> list[dict]:
        said: list[dict] = []
        for r in rows:
            text = "\n\n".join(b["text"] for b in r["content"] if b.get("type") == "text" and b["text"].strip())
            if r["role"] == "assistant":
                m = {"role": "assistant", "content": text or None}
                calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                         for b in r["content"] if b.get("type") == "tool_use"]
                kept = r.get("wire") or {}
                if kept.get("mind") == self.mind:
                    m.update({k: v for k, v in kept.items() if k in KEEP and k not in self.leaves_out})
                if kept.get("provider") == self.p.name:
                    for c in calls:
                        c.update(kept.get("extras", {}).get(c["id"], {}))
                if calls:
                    m["tool_calls"] = calls
                said.append(m)
                continue
            for b in r["content"]:
                if b.get("type") == "tool_result":
                    said.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": ("ERROR: " if b.get("is_error") else "") + b["content"]})
            seen = [self._picture(b) for b in r["content"] if b.get("type") == "picture"]
            if pictures := [p for p in seen if not isinstance(p, str)]:
                text = "\n\n".join(x for x in (text, *(p for p in seen if isinstance(p, str))) if x) or "(What you asked to see.)"
                said.append({"role": "user", "content": [{"type": "text", "text": text}, *(
                    {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{data}"}} for kind, data in pictures)]})
                continue
            text = "\n\n".join(x for x in (text, *seen) if x)
            if text and said and isinstance(said[-1]["content"], list):
                said[-1] = {"role": "user", "content": [*said[-1]["content"], {"type": "text", "text": text}]}
            elif text and said and said[-1]["role"] == "user":     # some local models take no two of these in a row
                said[-1] = {"role": "user", "content": said[-1]["content"] + "\n\n" + text}
            elif text:
                said.append({"role": "user", "content": text})
        return said

    def _give_way(self, why: str) -> bool:
        """The forms are alike, not the same: a server may refuse a field another one needs. If it names one that can be
        done without, that is left out from now on. True when something changed."""
        if m := re.search(r"max_tokens: \d+ > (\d+)", why):            # Anthropic says how much this model may write
            self.max_output = int(m.group(1))
            return True
        if re.search(r"\bimages?(_url)?\b|multi-?modal|\bvision\b", why, re.I) and "image" not in self.leaves_out and self.looking:
            if re.search(r"support|unknown variant|modal|vision|only.{0,20}text|accept", why, re.I) or self.looking <= set(self.spoiled):
                self.leaves_out.add("image")
            else:                                                     # this one is too large or broken, and others may not be
                self.spoiled |= {p: why[:200] for p in self.looking}
            return True
        why = re.sub(r"\beffort parameter\b", "output_config", why) if self.wire == "messages" else why
        names = (("cache_control", "output_config", "thinking") if self.wire == "messages" else
                 ("stream_options", "reasoning_effort", "max_completion_tokens", *KEEP))
        for n in names:
            if n in self.leaves_out or n not in why and not (n == "reasoning_effort" and re.search(r"reasoning.{0,3}effort", why)):
                continue
            if n == "reasoning_effort" and self.effort in ("xhigh", "max") and "reasoning_effort above high" not in self.leaves_out:
                n = "reasoning_effort above high"
            self.leaves_out.add(n)
            return True
        return False

    # ---------------------------------------------------------------- the answer
    async def _once(self, system: str, tools: list[dict], rows: list[dict]) -> Answer:
        async with self.client.stream("POST", self.address, json=self.body(system, tools, rows)) as r:
            if r.status_code != 200:
                raise self._wrong(r.status_code, (await r.aread()).decode("utf-8", "replace"), r.headers)
            read = _Messages() if self.wire == "messages" else _Chat()
            if "json" in r.headers.get("content-type", ""):            # a server that doesn't stream
                read.whole(json.loads(await r.aread()))
            else:
                async for line in r.aiter_lines():
                    if not line.startswith("data:") or not (data := line[5:].strip()) or data == "[DONE]":
                        continue
                    ev = json.loads(data)
                    if ev.get("error") or ev.get("type") == "error":
                        e = ev.get("error") or {}
                        code = e.get("code") if isinstance(e, dict) else None
                        raise self._wrong(code if isinstance(code, int) else 0, data, {})
                    read.event(ev)
        if not read.ended:
            raise ApiError("network", "the answer broke off before its end")
        a = read.answer()
        a.model = a.model or self.mind
        a.wire = {**a.wire, "mind": self.mind, "provider": self.p.name} if a.wire else {}
        return a

    def _wrong(self, status: int, text: str, head) -> ApiError:
        try:
            e = json.loads(text)
            e = e[0] if isinstance(e, list) else e
            e = e.get("error", e)
            said, sort = (str(e.get("message") or e), f"{e.get('type')} {e.get('code')} {e.get('status')}") if isinstance(e, dict) else (str(e), "")
        except (ValueError, AttributeError, IndexError):
            said, sort = " ".join(re.sub(r"<[^>]+>", " ", text).split()), ""
        words = f"{status or 'error'} from {self.p.title}: {said[:600]}"
        if status in (401, 403) or "authentication" in sort:
            return ApiError("signin", words)
        if status in (402, 429) or re.search(r"rate_limit|RESOURCE_EXHAUSTED", sort):
            wait = _seconds(head.get("retry-after"))
            if status == 402 or SPENT.search(sort + said) and not wait:
                return ApiError("cap", words)
            wait = wait or 20
            at = f"; resets at {datetime.now() + timedelta(seconds=wait):%H:%M}" if wait > PATIENCE_S else ""
            return ApiError("cap", words + at, wait)
        if self.wire == "messages" and status == 400 and "signature" in said:
            return ApiError("unsigned", words)
        if status == 413 or status in (0, 400, 422) and TOO_LONG.search(said) and (
                "context" in said.lower() or not re.search(r"max_(completion_|output_)?tokens", said)):
            return ApiError("toolong", words)
        if status >= 500 or status == 408 or re.search(r"overloaded|api_error|timeout|unavailable", sort, re.I):
            return ApiError("service", words, _seconds(head.get("retry-after")))
        return ApiError("other", words)


def _seconds(v: str | None) -> float:
    try:
        return max(0.0, float(v or 0))
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime
            return max(0.0, parsedate_to_datetime(v).timestamp() - time.time())
        except (TypeError, ValueError):
            return 0.0


def _arguments(raw: str) -> dict:
    """What the mind wants to call a tool with. An input that can't be read is passed on as that, and the tool refuses it."""
    try:
        got = json.loads(raw or "{}")
        return got if isinstance(got, dict) else {"unreadable": raw}
    except ValueError:
        return {"unreadable": raw}


class _Messages:
    """Anthropic's stream: a block opens, grows and closes."""

    def __init__(self):
        self.blocks: dict[int, dict] = {}
        self.raw: dict[int, str] = {}
        self.stop = self.model = ""
        self.usage: dict = {}
        self.ended = False

    def whole(self, m: dict) -> None:
        self.blocks, self.stop, self.model = dict(enumerate(m.get("content") or [])), m.get("stop_reason") or "", m.get("model") or ""
        self.usage, self.ended = m.get("usage") or {}, True

    def event(self, ev: dict) -> None:
        kind, i = ev.get("type"), ev.get("index")
        if kind == "message_start":
            m = ev.get("message") or {}
            self.model, self.usage = m.get("model") or "", dict(m.get("usage") or {})
        elif kind == "content_block_start":
            self.blocks[i], self.raw[i] = dict(ev.get("content_block") or {}), ""
        elif kind == "content_block_delta":
            b, d = self.blocks[i], ev.get("delta") or {}
            if d.get("type") == "input_json_delta":
                self.raw[i] += d.get("partial_json") or ""
            else:
                for k in ("text", "thinking", "signature"):
                    if k in d:
                        b[k] = (b.get(k) or "") + d[k]
        elif kind == "message_delta":
            self.stop = (ev.get("delta") or {}).get("stop_reason") or self.stop
            self.usage.update({k: v for k, v in (ev.get("usage") or {}).items() if v is not None})
        elif kind == "message_stop":
            self.ended = True

    def answer(self) -> Answer:
        for i, raw in self.raw.items():
            if self.blocks[i].get("type") == "tool_use" and raw:
                self.blocks[i]["input"] = _arguments(raw)
        blocks = [b for _, b in sorted(self.blocks.items()) if b.get("type") != "text" or b.get("text", "").strip()]
        stop = {"max_tokens": "length", "model_context_window_exceeded": "length", "refusal": "refused", "tool_use": "tools"}.get(self.stop, "end")
        return Answer(blocks, stop, self.model, {k: self.usage.get(k) or 0 for k in (
            "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")})


class _Chat:
    """OpenAI's stream: pieces of one message. Tool calls grow by their index."""

    def __init__(self):
        self.text, self.stop, self.model, self.usage, self.ended = "", "", "", {}, False
        self.calls: dict[int, dict] = {}
        self.kept: dict = {}

    def whole(self, m: dict) -> None:
        for c in m.get("choices") or []:
            c["delta"] = c.get("message") or {}
        self.event(m)

    def event(self, ev: dict) -> None:
        self.model = ev.get("model") or self.model
        self.usage = ev.get("usage") or self.usage
        for c in (ev.get("choices") or [])[:1]:
            d = c.get("delta") or {}
            self.text += d.get("content") or ""
            for k in KEEP:
                if isinstance(d.get(k), str):
                    self.kept[k] = self.kept.get(k, "") + d[k]
                elif isinstance(d.get(k), list):
                    for part in d[k]:
                        _grow(self.kept.setdefault(k, []), part)
            for n, tc in enumerate(d.get("tool_calls") or []):
                i = tc.get("index")
                if i is None:            # some servers send whole calls, without a number
                    i = len(self.calls) if tc.get("id") not in [c["id"] for c in self.calls.values()] else n
                f, mine = tc.get("function") or {}, self.calls.setdefault(i, {"id": "", "name": "", "raw": "", "extras": {}})
                mine["id"] = tc.get("id") or mine["id"]
                mine["name"] = f.get("name") or mine["name"]
                args = f.get("arguments")
                mine["raw"] += json.dumps(args) if isinstance(args, dict) else args or ""
                mine["extras"].update({k: v for k, v in tc.items() if k not in ("index", "id", "type", "function") and v is not None})
            if c.get("finish_reason"):
                self.stop, self.ended = c["finish_reason"], True

    def answer(self) -> Answer:
        blocks, extras = [{"type": "text", "text": self.text}] if self.text.strip() else [], {}
        for _, c in sorted(self.calls.items()):
            cid = c["id"] or f"call_{uuid.uuid4().hex[:20]}"
            blocks.append({"type": "tool_use", "id": cid, "name": c["name"], "input": _arguments(c["raw"])})
            if c["extras"]:
                extras[cid] = c["extras"]
        u = self.usage
        cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        stop = {"length": "length", "content_filter": "refused"}.get(self.stop, "tools" if self.calls else "end")
        return Answer(blocks, stop, self.model, {"input_tokens": max(0, int(u.get("prompt_tokens") or 0) - cached),
                                                 "cache_read_input_tokens": cached, "cache_creation_input_tokens": 0,
                                                 "output_tokens": int(u.get("completion_tokens") or 0),
                                                 **({"cost": u["cost"]} if isinstance(u.get("cost"), (int, float)) else {})},
                      {**self.kept, **({"extras": extras} if extras else {})})


def _grow(parts: list[dict], new: dict) -> None:
    """Reasoning comes in pieces with an index and a type; those of one block become one again."""
    same = next((p for p in parts if new.get("index") is not None and (p.get("index"), p.get("type")) == (new.get("index"), new.get("type"))), None)
    if same is None:
        parts.append(dict(new))
        return
    for k, v in new.items():
        if k in ("text", "summary", "data") and isinstance(v, str):
            same[k] = (same.get(k) or "") + v
        elif v is not None:
            same[k] = v
