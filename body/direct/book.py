"""A session's file: what was said in it, one JSON object a line, only ever added to.

Lines of a mind and of its tools are in the form of Claude Code's own transcripts, so body/engines/stream.py reads them. The
instructions and the list of tools are written down with the session and stay as they were when it opened: a prompt cache
holds only as long as what stands before it is the same, and Claude's API refuses a mind's own earlier thinking once it isn't."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class Book:
    def __init__(self, path: Path | None, session: str):
        self.path, self.session = path, session
        self.rows: list[dict] = []          # role, content, and what api.py keeps with an answer
        self.system, self.tools = "", []
        self.cost = 0.0
        self._held: list[dict] = []         # said to the mind, and not answered yet

    # ---- reading
    def open(self) -> bool:
        """False when there is no such session."""
        if self.path is None or not self.path.is_file():
            return False
        raw = self.path.read_bytes()
        if raw and not raw.endswith(b"\n"):                  # the machine went down in the middle of a line
            with self.path.open("ab") as fh:
                fh.write(b"\n")
        for ln in raw.decode("utf-8", "replace").split("\n"):    # not splitlines: U+2028 and its like stand in what tools print, and end no row here
            try:
                self._take(json.loads(ln))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        self._mend()
        return bool(self.system)

    def _take(self, r: dict) -> None:
        kind = r["type"]
        if kind in ("user", "assistant"):
            m = r["message"]
            self.rows.append({"role": kind, "content": m["content"], **({"wire": r["wire"]} if r.get("wire") else {}),
                              **({"usage": m["usage"]} if m.get("usage") else {})})
            self.cost += float(r.get("cost") or 0)
        elif kind == "session":
            self.system, self.tools = r["system"], r["tools"]
        elif kind == "tools":
            self.tools = r["tools"]
            self._unsign()
        elif kind == "unsigned":
            self._unsign()
        elif kind == "compacted":
            self.rows = []

    def _mend(self) -> None:
        """Calls that nobody answered: the breath ended in the middle of them."""
        calls = [b["id"] for b in self.rows[-1]["content"] if b.get("type") == "tool_use"] if self.rows and self.rows[-1]["role"] == "assistant" else []
        if calls:
            self.add("user", [{"type": "tool_result", "tool_use_id": i, "is_error": True, "content":
                               "This call was broken off with the breath it was in. It may have been carried out, or in part: look before you do it again."}
                              for i in calls])

    def _unsign(self) -> None:
        for r in self.rows:
            r["unsigned"] = True

    # ---- writing
    def begin(self, system: str, tools: list[dict]) -> None:
        self.system, self.tools = system, tools
        self._write({"type": "session", "system": system, "tools": tools})

    def new_tools(self, tools: list[dict]) -> None:
        self.tools = tools
        self._unsign()
        self._write({"type": "tools", "tools": tools})

    def unsign(self) -> None:
        self._unsign()
        self._write({"type": "unsigned"})

    def hold(self, text: str) -> None:
        """Something said to the mind. It is written down once it was answered: a try that failed leaves nothing behind,
        and the body will say it again."""
        row = {"role": "user", "content": [{"type": "text", "text": text}]}
        self.rows.append(row)
        self._held.append(row)

    def add(self, role: str, content: list[dict], *, wire: dict | None = None, usage: dict | None = None, model: str = "", cost: float = 0) -> None:
        self.keep()
        self.rows.append({"role": role, "content": content, **({"wire": wire} if wire else {}), **({"usage": usage} if usage else {})})
        self.cost += cost
        self._write({"type": role, "message": {"role": role, "content": content, **({"model": model} if model else {}), **({"usage": usage} if usage else {})},
                     **({"wire": wire} if wire else {}), **({"cost": cost} if cost else {})})

    def keep(self) -> None:
        for r in self._held:
            self._write({"type": "user", "message": r})
        self._held = []

    def fresh(self) -> list[dict]:
        """What was said since the mind's last word, when that is all that was: no results of its own calls among it."""
        n = len(self.rows)
        while n and self.rows[n - 1]["role"] == "user" and all(b.get("type") == "text" for b in self.rows[n - 1]["content"]):
            n -= 1
        return self.rows[n:]

    def compacted(self, rows: list[dict]) -> None:
        """The conversation starts again from these. What went before stays in the file."""
        self.rows = rows
        self._held = []
        self._write({"type": "compacted"})
        for r in rows:
            self._write({"type": r["role"], "message": {"role": r["role"], "content": r["content"]}})

    def _write(self, row: dict) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        row = {**row, "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"), "sessionId": self.session}
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
