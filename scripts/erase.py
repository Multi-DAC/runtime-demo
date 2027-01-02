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
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import paths, procs, sync  # noqa: E402
from body.machine import QUIET, git  # noqa: E402

GONE = "[erased]"
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv"}
WIDE = b"\xff\xfe"                   # how a text begins that Windows has written with two bytes to a letter


def spellings(words: str) -> list[str]:
    """The words as they stand in a text, and as they stand inside JSON."""
    return list(dict.fromkeys([words, json.dumps(words, ensure_ascii=False)[1:-1], json.dumps(words)[1:-1]]))


def forms(words: str) -> list[bytes]:
    return [w.encode("utf-8") for w in spellings(words)]


def places(home: Path, state: Path) -> list[Path]:
    """Every file that may hold them: of the home, of the body's state, and of each CLI's own records of this home. Not the index, which is made anew."""
    from body import engines
    from memory_mcp import sessions
    found = {f for _, f in sessions.transcripts(home)}
    for top in (home, state, *(d for n in engines.NAMES for d in engines.find(n).records(home))):
        for d, subs, names in os.walk(top):
            subs[:] = [s for s in subs if s not in SKIP and not (Path(d) == home and s == "index")]
            found |= {Path(d, n) for n in names if not re.search(r"-(wal|shm|journal)$", n)}
    return sorted(f for f in found if f.is_file() and not f.is_symlink())


def named(home: Path, state: Path, words: str) -> list[Path]:
    """What has them in its name, the innermost first."""
    found = []
    for top in (home, state):
        for d, subs, names in os.walk(top):
            subs[:] = [s for s in subs if s not in SKIP and not (Path(d) == home and s == "index")]
            found += [Path(d, n) for n in (*names, *subs) if words in n]
    return sorted(found, key=lambda p: -len(p.parts))


def count(f: Path, words: str) -> tuple[int, str]:
    """(how often, what kind of file it is: "text", "database", or "other" for one that can't be changed without breaking it)."""
    try:
        data = f.read_bytes()
    except OSError as e:
        print(f"  can't be read: {f} ({e})")
        return 0, "other"
    if data.startswith(b"SQLite format 3\0"):
        return in_database(f, words)[0], "database"
    wide = [w.encode("utf-16-le") for w in spellings(words)]
    if data.startswith(WIDE):
        return sum(data.count(w) for w in wide), "text"
    spelled = forms(words)
    n = data.count(spelled[0]) or sum(data.count(w) for w in spelled[1:])
    return (n or sum(data.count(w) for w in wide), "other") if b"\0" in data else (n, "text")


def clean(data: bytes, words: list[bytes], gone: bytes = GONE.encode()) -> bytes:
    for w in sorted(words, key=len, reverse=True):
        data = data.replace(w, gone)
    return data


def rewrite(f: Path, words: str) -> None:
    data, seen = f.read_bytes(), f.stat()
    new = clean(data, [w.encode("utf-16-le") for w in spellings(words)], GONE.encode("utf-16-le")) if data.startswith(WIDE) else clean(data, forms(words))
    tmp = f.with_name(f.name + ".erasing")
    tmp.touch(0o600)
    tmp.write_bytes(new)
    shutil.copymode(f, tmp)
    os.replace(tmp, f)
    os.utime(f, (seen.st_atime, seen.st_mtime))          # an entry is not newer for having a word less


def in_database(db: Path, words: str, change: bool = False) -> tuple[int, int]:
    """(rows with the words in any column, as such or as JSON has them; how many of these are no text, and stay)."""
    conn, n, stay = sqlite3.connect(str(db)), 0, 0
    try:
        conn.execute("PRAGMA secure_delete=ON")
        name = lambda x: '"' + x.replace('"', '""') + '"'
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            for col in [name(c[1]) for c in conn.execute(f"PRAGMA table_info({name(table)})")]:
                for w in spellings(words):
                    hit, text = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(typeof({col}) = 'text'), 0) FROM {name(table)} WHERE instr({col}, ?) > 0 "
                                             f"OR typeof({col}) = 'blob' AND instr({col}, ?) > 0", (w, w.encode())).fetchone()
                    n, stay = n + hit, stay + hit - text
                    if text and change:
                        conn.execute(f"UPDATE {name(table)} SET {col} = replace({col}, ?, ?) WHERE typeof({col}) = 'text' AND instr({col}, ?) > 0", (w, GONE, w))
        conn.commit()
        if change and n:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("VACUUM")
    except sqlite3.Error as e:
        print(f"  can't be looked through: {db} ({e})")
        return (1, 1) if change else (0, 0)
    finally:
        conn.close()
    return n, stay


# ------------------------------------------------------------------ the history
def commits_with(home: Path, words: str) -> int:
    """In what they change, in what they say, or in the name of a file."""
    if not (home / ".git").exists():
        return 0
    found = set()
    for w in spellings(words):
        for how in ([f"-S{w}", "--text"], ["-F", f"--grep={w}"]):
            p = subprocess.run([*git(home, "log"), "--all", "--format=%H", *how], capture_output=True, text=True, **QUIET)
            found |= set(p.stdout.split())
    p = subprocess.run([*git(home), "-c", "core.quotepath=false", "log", "--all", "--format=%x01%H", "--name-only", "--no-renames"], capture_output=True, **QUIET)
    for one in p.stdout.decode("utf-8", "replace").split("\x01")[1:]:
        commit, _, names = one.partition("\n")
        if words in names:
            found.add(commit)
    return len(found)


def rewritten(stream, words: list[bytes]):
    """git's own export of a repository, with the words taken out of every file and every message. In it, what is not a
    command stands behind `data <how many bytes>`, so the number has to be right again."""
    while line := stream.readline():
        if line.startswith(b"data "):
            data = clean(stream.read(int(line[5:])), words)
            yield b"data %d\n" % len(data) + data
        else:                          # the names of files stand in these
            yield clean(line, words) if line[:2] in (b"M ", b"D ", b"C ", b"R ") else line


def rewrite_history(home: Path, words: list[bytes]) -> None:
    out = subprocess.Popen([*git(home), "-c", "core.quotepath=false", "fast-export", "--all", "--signed-tags=strip", "--tag-of-filtered-object=rewrite", "--reencode=no"],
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
        print("The agent is running. Stop it first, or it writes them down again while they are taken out.")
        return 1

    def found() -> dict[Path, tuple[int, str]]:
        return {f: c for f in places(home, state) if (c := count(f, words))[0]}
    hits, called, commits = found(), named(home, state, words), commits_with(home, words)
    for f, (n, kind) in hits.items():
        print(f"  {n:>4}  {f}" + ("   (neither text nor a database: to take them out would break it. It stays as it is)" if kind == "other" else ""))
    for f in called:
        print(f"  its name  {f}")
    print(f"{sum(n for n, _ in hits.values())} times in {len(hits)} files, in the names of {len(called)}, in {commits} commits of the home's history.")
    mine = {f: kind for f, (_, kind) in hits.items() if kind != "other"}
    if not (mine or called or commits and history):
        print("Nothing that could be taken out." + (" The history still has them: add --history." if commits else ""))
        return 1 if hits else 0
    if "--yes" not in args and ask(f"Each becomes {GONE}{', and the history is rewritten' if history else ''}. This can't be undone. Type erase: ").strip() != "erase":
        print("Nothing was changed.")
        return 1
    for f, kind in mine.items():
        in_database(f, words, change=True) if kind == "database" else rewrite(f, words)
    for p in called:
        p.rename(p.with_name(p.name.replace(words, GONE)))
    if (home / ".git").exists() and (wrong := sync.commit(home, "words erased")):
        print(f"The home could not be committed: {wrong}")
    if history and commits:
        rewrite_history(home, forms(words))
    print("The index is being built again …")
    subprocess.run([sys.executable, str(RUNTIME / "memory_mcp" / "index.py"), "build"], stdout=subprocess.DEVNULL,
                   env={**os.environ, "PYTHONUTF8": "1"}, **QUIET)
    left, later = [*found(), *named(home, state, words)], commits_with(home, words)
    index = home / "index" / "memory.db"
    if index.is_file() and in_database(index, words, change=True)[1]:
        left.append(index)
    print("Done." if not left else "STILL THERE, and only you can say what becomes of them:\n  " + "\n  ".join(map(str, left)))
    if later:
        print(f"{later} commits still have them" + (", this last one among them, as what was taken out" if not history else "") + ". --history rewrites those.")
    if subprocess.run([*git(home, "remote")], capture_output=True, text=True, **QUIET).stdout.strip():
        print(f"The home has a remote, which still has all of it until you push the new history over it: git -C \"{home}\" push --force --all")
    if to := paths.ruled("AGENT_BACKUP_TO"):
        from body.backup import NAME, SESSIONS
        kept = [f.name for f in Path(os.path.expanduser(to)).glob("*.backup") if NAME.fullmatch(f.name) or SESSIONS.fullmatch(f.name)]
        if kept:
            print(f"The {len(kept)} backups in {to} still have it. Those called agent-… go by themselves, one a night; those called sessions-… are kept for good.\n"
                  "Delete the ones from before today if it must be gone from there too: what is still here is copied anew in the next nights.")
    print("Out of reach from here: files that are packed or locked (a zip, a PDF, the runtime's own backups), snapshots of this disk, repositories of their own "
          "inside the home, other spellings, what a CLI keeps outside of this home's records, and what the messengers and the model's maker have stored.")
    return 1 if left else 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
