"""A model's API on this machine that answers from a list, in both forms, and refuses what the real ones refuse: a call
without its result, a result without its call, a mind's earlier thinking behind anything that was changed."""
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Fake:
    """`answers`: one for each question, in order; the last is given to all further ones. Each is a dict or a function of
    the question that returns one: text, calls [(name, arguments)], think, stop, or status with error (and headers)."""

    def __init__(self, *answers, models=None, signs=True, extra=None):
        self.todo, self.asked, self.models, self.signs, self.extra = list(answers), [], models, signs, extra or {}
        self.keys, self.n, self.lock = [], 0, threading.Lock()
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send(self, status, body, kind="application/json", headers=()):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(status)
                for k, v in {"Content-Type": kind, "Content-Length": str(len(raw)), **dict(headers)}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                fake.keys.append(self.headers.get("x-api-key") or self.headers.get("Authorization"))
                path = self.path.split("?")[0]
                if path in fake.extra:
                    return self.send(200, fake.extra[path])
                if not path.endswith("/models"):
                    return self.send(404, {"error": {"message": "not found"}})
                if fake.models is None:
                    return self.send(401, {"error": {"message": "invalid api key", "type": "authentication_error"}})
                self.send(200, {"data": fake.models})

            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path in fake.extra:
                    return self.send(200, fake.extra[self.path])
                with fake.lock:
                    fake.asked.append(q)
                    fake.keys.append(self.headers.get("x-api-key") or self.headers.get("Authorization"))
                    form = _Messages if self.path.endswith("/messages") else _Chat
                    if wrong := form.wrong(q, fake.signs):
                        return self.send(400, {"error": {"message": wrong, "type": "invalid_request_error"}})
                    a = fake.todo.pop(0) if len(fake.todo) > 1 else fake.todo[0]
                a = a(q) if callable(a) else a
                time.sleep(a.get("wait", 0))
                if a.get("status"):
                    return self.send(a["status"], {"error": {"message": a["error"], "type": a.get("type", "")}}, headers=a.get("headers", {}))
                events = form.events(q, a, fake)
                raw = b"".join((f"event: {e['type']}\n" if "type" in e else "").encode() + b"data: " + json.dumps(e).encode() + b"\n\n" for e in events)
                self.send(200, raw + (b"" if form is _Messages or a.get("broken") else b"data: [DONE]\n\n"), "text/event-stream")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.handle_error = lambda *a: None             # a breath that is ended in a test hangs up on it
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def next_id(self):
        self.n += 1
        return self.n

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def _pieces(s, n=7):
    return [s[i:i + n] for i in range(0, len(s), n)] or [""]


def _eyes(q, kind):
    """What a mind without them says of a picture, and what any says of one that is too large."""
    there = [b for m in q["messages"] if isinstance(m["content"], list) for b in m["content"] if b["type"] == kind]
    if there and "blind" in q["model"]:
        return "messages.3.content: this model does not support image input"
    return "image dimensions exceed the largest allowed" if any("SFVHRQ" in json.dumps(b) for b in there) else ""        # HUGE, in base64


class _Chat:
    @staticmethod
    def wrong(q, signs):
        if "no_effort" in q["model"] and "reasoning_effort" in q:
            return "Unrecognized request argument supplied: reasoning_effort"
        if q["messages"][0]["role"] != "system":
            return "no system message"
        if why := _eyes(q, "image_url"):
            return why
        due = []
        for m in q["messages"]:
            if m["role"] == "tool":
                if m["tool_call_id"] not in due:
                    return f"a result for {m['tool_call_id']}, which nobody called"
                due.remove(m["tool_call_id"])
                continue
            if due:
                return f"no result for {due}"
            for c in m.get("tool_calls") or []:
                json.loads(c["function"]["arguments"])
                if signs and c.get("extra_content", {}).get("google", {}).get("thought_signature") != "sig-" + c["id"]:
                    return f"function call {c['id']} is missing a thought_signature"
                due.append(c["id"])
        return f"no result for {due}" if due else ""

    @staticmethod
    def events(q, a, fake):
        base = {"object": "chat.completion.chunk", "model": q["model"]}

        def ev(delta, stop=None):
            return {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": stop}]}
        out = [ev({"role": "assistant", "content": ""})]
        out += [ev({"reasoning_content": p}) for p in _pieces(a["think"])] if a.get("think") else []
        out += [ev({"content": p}) for p in _pieces(a.get("text", ""))]
        for i, (name, args) in enumerate(a.get("calls", [])):
            cid, raw = f"call_{fake.next_id()}", args if isinstance(args, str) else json.dumps(args)
            sign = {"extra_content": {"google": {"thought_signature": "sig-" + cid}}} if fake.signs else {}
            out.append(ev({"tool_calls": [{"index": i, "id": cid, "type": "function", "function": {"name": name, "arguments": ""}, **sign}]}))
            out += [ev({"tool_calls": [{"index": i, "function": {"arguments": p}}]}) for p in _pieces(raw, 20)]
        if a.get("broken"):
            return out
        out.append(ev({}, a.get("stop") or ("tool_calls" if a.get("calls") else "stop")))
        size = a.get("size") or len(json.dumps(q)) // 4
        return [*out, {**base, "choices": [], "usage": {"prompt_tokens": size, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": size // 2}}}]


def _sign(q, k, j):
    """What a thinking block is bound to: all that stood before it."""
    before = [q["system"], q.get("tools"), [m["content"] for m in q["messages"][:k]], q["messages"][k]["content"][:j] if k < len(q["messages"]) else []]
    text = json.dumps(before, sort_keys=True)
    return hashlib.sha1(text.replace(', "cache_control": {"type": "ephemeral"}', "").encode()).hexdigest()


class _Messages:
    @staticmethod
    def wrong(q, signs):
        if why := _eyes(q, "image"):
            return why
        due = []
        for k, m in enumerate(q["messages"]):
            kinds = [b["type"] for b in m["content"]]
            if m["role"] == "assistant":
                if due:
                    return f"messages.{k}: `tool_use` ids were found without `tool_result` blocks immediately after: {due}"
                due = [b["id"] for b in m["content"] if b["type"] == "tool_use"]
                for j, b in enumerate(m["content"]):
                    if signs and b["type"] == "thinking" and b["signature"] != _sign(q, k, j):
                        return f"messages.{k}.content.{j}: Invalid `signature` in `thinking` block. The block is bound to a different conversation."
                continue
            got = [b["tool_use_id"] for b in m["content"] if b["type"] == "tool_result"]
            if sorted(got) != sorted(due) or got and "text" in kinds[:len(got)]:
                return f"messages.{k}: results {got} for the calls {due}"
            due = []
        return "messages: first message must use the user role" if q["messages"][0]["role"] != "user" else ""

    @staticmethod
    def events(q, a, fake):
        size = a.get("size") or len(json.dumps(q)) // 4
        out = [{"type": "message_start", "message": {"model": q["model"], "usage": {"input_tokens": 5, "cache_read_input_tokens": size, "output_tokens": 1}}},
               {"type": "ping"}]
        i = 0

        def block(start, deltas):
            nonlocal i
            out.append({"type": "content_block_start", "index": i, "content_block": start})
            out.extend({"type": "content_block_delta", "index": i, "delta": d} for d in deltas)
            out.append({"type": "content_block_stop", "index": i})
            i += 1
        if a.get("think"):
            block({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": _sign(q, len(q["messages"]), 0)}])
        if a.get("text"):
            block({"type": "text", "text": ""}, [{"type": "text_delta", "text": p} for p in _pieces(a["text"])])
        for name, args in a.get("calls", []):
            raw = args if isinstance(args, str) else json.dumps(args)
            block({"type": "tool_use", "id": f"toolu_{fake.next_id()}", "name": name, "input": {}},
                  [{"type": "input_json_delta", "partial_json": p} for p in _pieces(raw, 20)])
        if a.get("broken"):
            return out
        stop = a.get("stop") or ("tool_use" if a.get("calls") else "end_turn")
        return [*out, {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 10}}, {"type": "message_stop"}]
