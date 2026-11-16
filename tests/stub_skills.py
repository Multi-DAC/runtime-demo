"""Do project skills in <home>/.claude/skills and the papers MCP server reach a session started the way
the body starts them (--setting-sources user, explicit --settings/--mcp-config)? Stub identity."""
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


def main() -> int:
    home = Path(tempfile.mkdtemp(prefix="agent-stubskills-"))
    (home / "memory").mkdir()
    (home / "CLAUDE.md").write_text("# Plumbing test\nYou are a plumbing test process, not Agent. Answer tersely.\n", encoding="utf-8")
    src = Path(r"C:\Users\user\agent\.claude\skills\youtube-transcript")
    shutil.copytree(src, home / ".claude" / "skills" / "youtube-transcript")
    os.environ["AGENT_HOME"] = str(home)
    cfg = replace(load(), home=home, state_dir=home / "state", self_model="claude-opus-5", effort_drive="low")
    (home / "state").mkdir()
    s = Session(cfg)
    r = s.breathe("Two questions, one line each: (1) Is a skill or slash command named 'youtube-transcript' "
                  "available to you in this session? yes/no. (2) List the names of any MCP tools you have whose "
                  "server is 'papers' (e.g. search_arxiv); say 'none' if none.", kind="telegram", label="skills")
    print(r.text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
