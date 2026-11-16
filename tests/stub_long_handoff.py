"""Does a long handoff reach the model whole through the SessionStart hook? Stub identity.
Writes a ~14,000-character handoff whose last line carries a code word, and asks for it."""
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
from body.session import Session  # noqa: E402


def main() -> int:
    home = Path(tempfile.mkdtemp(prefix="agent-stublong-"))
    (home / "memory").mkdir()
    (home / "state").mkdir()
    (home / "CLAUDE.md").write_text("# Plumbing test\nYou are a plumbing test process, not Agent. Answer tersely.\n", encoding="utf-8")
    body = "\n\n".join(f"Paragraph {i}: " + ("lorem ipsum dolor sit amet " * 9).strip() for i in range(1, 56))
    (home / "memory" / "handoff.md").write_text(f"# Long handoff (stub)\n\n{body}\n\nThe code word on the last line is PELICAN-7.\n", encoding="utf-8")
    size = (home / "memory" / "handoff.md").stat().st_size
    os.environ["AGENT_HOME"] = str(home)
    cfg = replace(load(), home=home, state_dir=home / "state", self_model="claude-opus-5", effort_conversation="low")
    r = Session(cfg).breathe("Two lines: (1) the code word on the last line of the Handoff section of your orientation; "
                             "(2) how many 'Paragraph N' paragraphs that handoff contained.", kind="telegram", label="long")
    print(f"handoff size: {size:,} bytes")
    print(r.text)
    ok = "PELICAN-7" in r.text and "55" in r.text
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
