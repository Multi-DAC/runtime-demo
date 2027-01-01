"""Take words out of everything that the agent keeps: its home, the body's state, the CLI's own records, the index, and with
--history out of every commit of the home as well.

    python scripts/erase.py "the exact words"                    shows where they stand, and asks
    python scripts/erase.py "the exact words" --history          also rewrites the home's git history

`forget` lets a memory fade, and keeps it. This is for what must not be kept: somebody's address, a thing told in confidence.
It is Operator's to run, with the body stopped. It can't reach what has left this computer: a remote that the home is pushed
to, backups, the companies whose services carried the messages. It says so at the end."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import paths, procs  # noqa: E402
from body.machine import QUIET, git  # noqa: E402
from body.sync import AUTHOR  # noqa: E402

GONE = "[erased]"
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def forms(words: str) -> list[bytes]:
    """The words as they stand in a text, and as they stand inside JSON."""
    out = [words, json.dumps(words, ensure_ascii=False)[1:-1], json.dumps(words)[1:-1]]
    return [w.encode("utf-8") for w in dict.fromkeys(out)]


def files(home: Path, state: Path) -> list[Path]:
    """Every file that may hold them, but for the databases, which are asked in their own way."""
    from memory_mcp import sessions
    found = {f for _, f in sessions.transcripts(home)}
    for top in (home, state):
        for d, subs, names in os.walk(top):
            subs[:] = [s for s in subs if s not in SKIP and not (Path(d) == home and s == "index")]
            found |= {Path(d, n) for n in names if not re.search(r"\.db(-wal|-shm)?$", n)}
    return sorted(f for f in found if f.is_file() and not f.is_symlink())


def count(f: Path, words: list[bytes]) -> int:
    try:
        data = f.read_bytes()
    except OSError as e:
        print(f"  can't be read: {f} ({e})")
        return 0
    return sum(data.count(w) for w in words[:1]) or sum(data.count(w) for w in words[1:])


def clean(data: bytes, words: list[bytes]) -> bytes:
    for w in sorted(words, key=len, reverse=True):
        data = data.replace(w, GONE.encode())
    return data


def in_database(db: Path, words: str, change: bool = False) -> int:
    """Rows of the body's database with the words in any column, as such or as JSON has them."""
    if not db.is_file():
        return 0
    conn, n = sqlite3.connect(str(db)), 0
    try:
        conn.execute("PRAGMA secure_delete=ON")
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            for col in [c[1] for c in conn.execute(f'PRAGMA table_info("{table}")')]:
                for w in [f.decode() for f in forms(words)]:
                    hit = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE instr("{col}", ?) > 0', (w,)).fetchone()[0]
                    n += hit
                    if hit and change:
                        conn.execute(f'UPDATE "{table}" SET "{col}" = replace("{col}", ?, ?) WHERE instr("{col}", ?) > 0', (w, GONE, w))
        conn.commit()
        if change and n:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("VACUUM")
    finally:
        conn.close()
    return n


# ------------------------------------------------------------------ the history
def commits_with(home: Path, words: str) -> int:
    if not (home / ".git").exists():
        return 0
    p = subprocess.run([*git(home, "log"), "--all", "--format=%H", f"-S{words}"], capture_output=True, text=True, **QUIET)
    said = subprocess.run([*git(home, "log"), "--all", "--format=%H", "-F", f"--grep={words}"], capture_output=True, text=True, **QUIET)
    return len(set(p.stdout.split()) | set(said.stdout.split()))


def rewritten(stream, words: list[bytes]):
    """git's own export of a repository, with the words taken out of every file and every message. In it, what is not a
    command stands behind `data <how many bytes>`, so the number has to be right again."""
    while line := stream.readline():
        if line.startswith(b"data "):
            data = clean(stream.read(int(line[5:])), words)
            yield b"data %d\n" % len(data) + data
        else:
            yield line


def rewrite_history(home: Path, words: list[bytes]) -> None:
    out = subprocess.Popen([*git(home, "fast-export"), "--all", "--signed-tags=strip", "--tag-of-filtered-object=rewrite", "--reencode=no"],
                           stdout=subprocess.PIPE, **QUIET)
    back = subprocess.Popen([*git(home, "fast-import"), "--force", "--quiet"], stdin=subprocess.PIPE, **QUIET)
    for part in rewritten(out.stdout, words):
        back.stdin.write(part)
    back.stdin.close()
    if out.wait() or back.wait():
        raise SystemExit("git could not rewrite the history. Nothing was lost: the old commits are still there (git reflog).")
    for args in (["reset", "--quiet"], ["reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all"], ["gc", "--quiet", "--prune=now"]):
        subprocess.run([*git(home, args[0]), *args[1:]], check=True, **QUIET)


# ------------------------------------------------------------------
def main(args: list[str], ask=input) -> int:
    given = [a for a in args if not a.startswith("--")]
    if len(given) != 1 or len(given[0].strip()) < 4:
        print(__doc__)
        return 2
    if os.environ.get("AGENT_BODY_BREATH"):
        print("This is Operator's to run.")
        return 1
    home, state, words, history = paths.home(), paths.state(), given[0], "--history" in args
    if procs.lock_holder(state):
        print("The body runs. Stop it first, or it writes them down again while they are taken out.")
        return 1
    spelled = forms(words)
    hits = {f: n for f in files(home, state) if (n := count(f, spelled))}
    rows, commits = in_database(state / "body.db", words), commits_with(home, words)
    for f, n in hits.items():
        print(f"  {n:>4}  {f}")
    print(f"{sum(hits.values())} times in {len(hits)} files, {rows} times in the body's database, in {commits} commits of the home's history.")
    if not (hits or rows or commits and history):
        print("Nothing to take out." + (" The history still has them: add --history." if commits else ""))
        return 0
    if "--yes" not in args and ask(f"Each becomes {GONE}{', and the history is rewritten' if history else ''}. This can't be undone. Type erase: ").strip() != "erase":
        print("Nothing was changed.")
        return 1
    for f in hits:
        seen = f.stat()
        tmp = f.with_name(f.name + ".erasing")
        tmp.write_bytes(clean(f.read_bytes(), spelled))
        os.replace(tmp, f)
        os.utime(f, (seen.st_atime, seen.st_mtime))          # an entry is not newer for having a word less
    in_database(state / "body.db", words, change=True)
    if (home / ".git").exists() and hits:
        subprocess.run([*git(home, "add"), "-A"], **QUIET)
        subprocess.run([*git(home), *AUTHOR, "commit", "-q", "-m", "words erased"], **QUIET)
    if history and commits:
        rewrite_history(home, spelled)
    print("The index is being built again …")
    subprocess.run([sys.executable, str(RUNTIME / "memory_mcp" / "index.py"), "build"], stdout=subprocess.DEVNULL,
                   env={**os.environ, "PYTHONUTF8": "1"}, **QUIET)
    left = {f: n for f in files(home, state) if (n := count(f, spelled))}
    later = commits_with(home, words)
    print("Done." if not left else "STILL THERE: " + ", ".join(map(str, left)))
    if later:
        print(f"{later} commits still have them" + (", this last one among them, as what was taken out" if not history else "") + ". --history rewrites those.")
    if subprocess.run([*git(home, "remote")], capture_output=True, text=True, **QUIET).stdout.strip():
        print(f"The home has a remote, which still has all of it until you push the new history over it: git -C \"{home}\" push --force --all")
    print("Out of reach from here: backups and snapshots of this disk, and what the messengers and the model's maker have stored.")
    return 1 if left else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
