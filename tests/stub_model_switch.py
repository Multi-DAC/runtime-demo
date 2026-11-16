"""Does a session keep its context when the next breath runs on a different model, in BOTH directions,
with real extended-thinking blocks and tool calls in the transcript? Stub identity.

Thinking blocks are signed per model; a different model cannot verify them. This checks that the CLI
handles the switch (strips or ignores them) rather than the API refusing the resumed breath."""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
sys.stdout.reconfigure(encoding="utf-8")

from body.config import load  # noqa: E402
from body.session import BreathError, Session  # noqa: E402


def run_direction(first: str, second: str, word: str) -> bool:
    home = Path(tempfile.mkdtemp(prefix="agent-stubswitch-"))
    (home / "memory").mkdir()
    (home / "state").mkdir()
    (home / "CLAUDE.md").write_text("# Plumbing test\nYou are a plumbing test process, not Agent. Answer tersely.\n", encoding="utf-8")
    (home / "memory" / "handoff.md").write_text("# Handoff (stub)\nFake.\n", encoding="utf-8")
    os.environ["AGENT_HOME"] = str(home)
    cfg = replace(load(), home=home, state_dir=home / "state", effort_conversation="high")
    s = Session(cfg)
    try:
        r1 = s.breathe(f"Think carefully, then: use the timeline tool for 2026-09-01 to 2026-09-04, and remember the code "
                       f"word {word}. Reply with the number of timeline lines and the word 'noted'.",
                       kind="telegram", label="m1", model=first, effort="high")
        r2 = s.breathe("Think it through, then one line: what code word did I give you, and which model are you now?",
                       kind="telegram", label="m2", model=second, effort="high")
    except BreathError as e:
        print(f"{first} -> {second}: FAILED with {str(e)[:300]}")
        return False
    used1 = list(r1.raw.get("modelUsage", {}).keys())
    used2 = list(r2.raw.get("modelUsage", {}).keys())
    think1 = r1.usage.get("output_tokens_details", {}).get("thinking_tokens")
    ok = word in r2.text and any(second.split("-")[1] in m for m in used2)
    print(f"{first} -> {second}: breath1 models {used1} thinking_tokens={think1} turns={r1.turns}; "
          f"breath2 models {used2} said: {r2.text.strip()[:120]!r} -> {'PASS' if ok else 'FAIL'}")
    return ok


def main() -> int:
    a = run_direction("claude-fable-5-1", "claude-opus-5", "HERON-42")     # the cap-fallback direction
    b = run_direction("claude-opus-5", "claude-fable-5-1", "OSPREY-7")     # coming back
    return 0 if (a and b) else 1


if __name__ == "__main__":
    sys.exit(main())
