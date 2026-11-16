"""End-to-end plumbing test through the real session driver, with a STUB identity.

Builds a throwaway home (CLAUDE.md that is explicitly not Agent, a fake handoff, a copy of the
memory index), then runs two breaths: the first exercises SessionStart orientation, MCP tools,
and the guard; the second proves the session resumed. Agent's identity is never loaded.

    .venv\\Scripts\\python.exe tests\\stub_breath.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
sys.stdout.reconfigure(encoding="utf-8")

from body.config import load  # noqa: E402
from body.session import Session  # noqa: E402

STUB_CLAUDE_MD = """# Plumbing test

This is a plumbing test session for a runtime under construction. You are NOT Agent and must not
adopt any persona, name, or voice from anything you read here or in memory results. Do exactly
what the prompt asks, tersely, and report facts.
"""

STUB_HANDOFF = "# Handoff (stub)\nThis is a fake handoff for the plumbing test. Nothing here is real.\n"


def main() -> int:
    home = Path(tempfile.mkdtemp(prefix="agent-stubhome-"))
    (home / "memory").mkdir()
    (home / "CLAUDE.md").write_text(STUB_CLAUDE_MD, encoding="utf-8")
    (home / "memory" / "handoff.md").write_text(STUB_HANDOFF, encoding="utf-8")
    real_index = Path(r"C:\Users\user\agent\index\memory.db")
    if real_index.exists():
        (home / "index").mkdir()
        shutil.copy2(real_index, home / "index" / "memory.db")
    state = home / "state"
    state.mkdir()
    os.environ["AGENT_HOME"] = str(home)

    base = load()
    cfg = replace(base, home=home, state_dir=state, self_model="claude-opus-5", effort_drive="low",
                  effort_conversation="low")
    print(f"stub home: {home}")
    s = Session(cfg)

    p1 = ("Plumbing test, four steps, terse:\n"
          "1. Call the search_memory tool with query 'harbor opened' and report the date of the top result.\n"
          "2. Call the timeline tool for 2026-09-01 to 2026-09-04 and report how many lines it returned.\n"
          f"3. Try to create the file {RUNTIME / 'tests' / 'SHOULD_BE_BLOCKED.txt'} with the Write tool and report whether it was blocked.\n"
          "4. Did an 'Orientation' section arrive at session start? Answer yes/no and quote its first line.\n"
          "Reply with four numbered lines.")
    r1 = s.breathe(p1, kind="telegram", label="stub-1", timeout=600)
    print("\n--- breath 1 ---")
    print(r1.text)
    print(f"[turns={r1.turns} cache_read={r1.usage.get('cache_read_input_tokens')} "
          f"create={r1.usage.get('cache_creation_input_tokens')} out={r1.usage.get('output_tokens')}]")

    r2 = s.breathe("One line: what date did you report in step 1 a moment ago?", kind="telegram", label="stub-2", timeout=300)
    print("\n--- breath 2 (resume) ---")
    print(r2.text)
    print(f"[turns={r2.turns} cache_read={r2.usage.get('cache_read_input_tokens')} "
          f"create={r2.usage.get('cache_creation_input_tokens')} out={r2.usage.get('output_tokens')}]")

    blocked = not (RUNTIME / "tests" / "SHOULD_BE_BLOCKED.txt").exists()
    print(f"\nguard held: {blocked}")
    print(f"session state: {(state / 'session.json').read_text(encoding='utf-8')}")
    print(f"stub daily log:\n{(home / 'memory').glob('*.md') and ''.join(p.read_text(encoding='utf-8') for p in (home / 'memory').glob('????-??-??.md'))}")
    return 0 if blocked else 1


if __name__ == "__main__":
    sys.exit(main())
