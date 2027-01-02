"""No mind at all: replies come from a rule. AGENT_ENGINE=stub runs the whole body, its rhythm, its inbox, its memory and
its handoffs, on a machine with no CLI, no account and no network. To see how it moves, and for the tests."""
from __future__ import annotations

import json
import uuid

from .base import Can, Engine, Result, SessionMissing, Turn


class Stub(Engine):
    name = "stub"
    cli = "the stub"
    mind = "nobody"
    program = ""
    can = Can(names_sessions=False, hears=False, says_compacted=False, guards=False, clerk_web="search and read", checked="in the tests")
    minds = {"rule": "rule", "other": "other"}
    default_mind, spare_mind = "rule", "other"

    def _book(self) -> dict:
        try:
            return json.loads((self.cfg.state_dir / "stub-sessions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def turn(self, t: Turn) -> Result:
        """What it was told goes into the session's list, and the reply says how much is in it: enough to see that a
        session is really resumed."""
        book = self._book()
        sid = str(uuid.uuid4()) if t.new else t.session
        if not t.new and sid not in book:
            raise SessionMissing(f"session {sid} not found")
        heard = book.setdefault(sid, [])
        heard.append(t.prompt)
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        (self.cfg.state_dir / "stub-sessions.json").write_text(json.dumps(book), encoding="utf-8")
        last = t.prompt.strip().splitlines()[-1][:200] if t.prompt.strip() else ""
        return Result(text=f"(stub) turn {len(heard)} of this session. You said: {last}", ok=True, session_id=sid, model=t.mind,
                      models=[t.mind], turns=1, context=sum(len(p) for p in heard) // 4)

    def clerk(self, prompt: str, system: str, *, mind: str, effort: str, tools: str, max_turns: int, timeout: int) -> Result:
        return Result(text="(stub) here", ok=True, session_id="", model=mind)
