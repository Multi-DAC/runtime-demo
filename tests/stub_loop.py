"""Run the whole main loop once against a stub home: one drive due now with rotate_after, no Telegram.
Checks: the drive breath runs, the body writes the daily log, the breath is recorded, the session rotates.

    .venv\\Scripts\\python.exe tests\\stub_loop.py
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8")

STUB_CLAUDE_MD = """# Plumbing test
This is a plumbing test session for a runtime under construction. You are NOT Agent and must not adopt
any persona from anything you read. Do exactly what the prompt asks, tersely.
"""


def main() -> int:
    home = Path(tempfile.mkdtemp(prefix="agent-stubloop-"))
    (home / "memory").mkdir()
    (home / "CLAUDE.md").write_text(STUB_CLAUDE_MD, encoding="utf-8")
    (home / "memory" / "handoff.md").write_text("# Handoff (stub)\nFake. Nothing here is real.\n", encoding="utf-8")
    real_index = Path(r"C:\Users\user\agent\index\memory.db")
    if real_index.exists():
        (home / "index").mkdir()
        shutil.copy2(real_index, home / "index" / "memory.db")
    state = home / "state"
    state.mkdir()
    now = datetime.now()
    drives = home / "drives.json"
    drives.write_text(json.dumps([
        {"name": "probe", "at": now.strftime("%H:%M"), "window_min": 30, "kind": "self", "effort": "low",
         "prompt": "Plumbing test drive, four steps, terse:\n"
                   "1. Call the timeline tool for the last 3 days; report how many lines came back.\n"
                   "2. Use WebSearch to search 'faster-whisper github' and report the first result's title in one line.\n"
                   "3. Call body_status and quote the line that starts with 'YOUR PROCESSES'.\n"
                   "4. Call rotate_session with reason 'plumbing test' and report what it said.\n"
                   "Reply with four numbered lines."},
        {"name": "probe2", "at": now.strftime("%H:%M"), "window_min": 30, "kind": "self", "effort": "low",
         "prompt": "Second plumbing drive, chained after the first. Reply with exactly: probe2 ran in a fresh session"},
        {"name": "later", "at": "23:59", "window_min": 1, "kind": "self", "prompt": "never"},
    ]), encoding="utf-8")
    env = {**os.environ, "AGENT_HOME": str(home), "AGENT_STATE_DIR": str(state), "AGENT_DRIVES_FILE": str(drives),
           "AGENT_SELF_MODEL": "claude-opus-5", "EFFORT_DRIVE": "low", "PYTHONUTF8": "1",
           "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}
    print(f"stub home: {home}")
    proc = subprocess.run([str(RUNTIME / ".venv" / "Scripts" / "python.exe"), "-u", str(RUNTIME / "body" / "main.py"), "--once"],
                          env=env, capture_output=True, timeout=900)
    print("--- body output ---")
    print(proc.stdout.decode("utf-8", "replace")[-3000:])
    print(proc.stderr.decode("utf-8", "replace")[-1500:])
    print(f"exit: {proc.returncode}")
    print("--- daily log written by the body ---")
    for p in sorted((home / "memory").glob("????-??-??.md")):
        print(p.read_text(encoding="utf-8")[-1500:])
    print("--- state ---")
    sj = json.loads((state / "session.json").read_text(encoding="utf-8"))
    print("session.json after rotate:", sj)
    hist = (state / "sessions.jsonl")
    print("sessions.jsonl:", hist.read_text(encoding="utf-8").strip() if hist.exists() else "(none)")
    conn = sqlite3.connect(str(state / "body.db"))
    print("drives:", conn.execute("SELECT name, status, detail FROM drives").fetchall())
    print("breaths:", conn.execute("SELECT kind, label, model, ok, turns, cache_read, cache_create, output_tokens FROM breaths").fetchall())
    rotated_by_request = hist.exists() and "requested by Agent" in hist.read_text(encoding="utf-8")
    fired = conn.execute("SELECT name, status FROM drives ORDER BY fired_at").fetchall()
    chained = [n for n, s in fired if s == "ok"] == ["probe", "probe2"]
    # probe2 ran after the rotation probe requested, so it opened a NEW session (2 sessions in history)
    sessions = len(hist.read_text(encoding="utf-8").splitlines()) if hist.exists() else 0
    ok = proc.returncode == 0 and rotated_by_request and chained and sessions >= 1 and sj.get("breaths") == 1
    print("rotated at Agent's request:", rotated_by_request, "| drives chained in order:", chained,
          "| probe2 in a fresh session:", sj.get("breaths") == 1)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
