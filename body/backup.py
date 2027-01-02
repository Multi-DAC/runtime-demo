"""The agent in one locked file: its home, the body's state, the settings and the keys. scripts/backup.py is how a person uses it.

The programs' own records of its sessions are too large for that, gigabytes in some months, and the programs delete them after a while (Claude
Code after thirty days). Each is sealed once, into a file of its night, `sessions-….backup`, and those files are never thinned out.

The form: the word AGENTBK1, 16 bytes of salt, then a zip in pieces of a megabyte, each sealed with AES-256-GCM under a key that scrypt makes
of the passphrase. A piece's number, and whether it is the last, are sealed with it, so none can be left out, moved or added. Each new file is
read back whole before it counts."""
from __future__ import annotations

import io
import os
import re
import sqlite3
import struct
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import paths
from .machine import only_mine

MAGIC, PIECE, SALT, TAG = b"AGENTBK1", 1 << 20, 16, 16
NAME = re.compile(r"agent-(\d{8}-\d{6})\.backup")
SESSIONS = re.compile(r"sessions-(\d{8}-\d{6})\.backup")
A_NIGHT = 1 << 30                                                 # bytes of sessions in one night, the oldest first: messages wait while it runs
SKIP = {"node_modules", "__pycache__", ".venv", "venv"}          # made again from what is kept
SHORTEST = 12                                                     # characters a passphrase has to have


class Trouble(Exception):
    pass


# ------------------------------------------------------------------ the lock
def _key(phrase: str, salt: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return AESGCM(Scrypt(salt=salt, length=32, n=1 << 17, r=8, p=1).derive(phrase.encode("utf-8")))


def _nonce(n: int, last: bool) -> bytes:
    return struct.pack(">3xQ?", n, last)


class Sealer(io.RawIOBase):
    """A file to write into, front to back."""

    def __init__(self, out, phrase: str):
        self.out, self.held, self.n, self.at = out, bytearray(), 0, 0
        salt = os.urandom(SALT)
        self.key = _key(phrase, salt)
        out.write(MAGIC + salt)

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self.held += data
        self.at += len(data)
        while len(self.held) > PIECE:          # one piece is always held back: the last has to know that it is
            self._seal(bytes(self.held[:PIECE]), False)
            del self.held[:PIECE]
        return len(data)

    def _seal(self, piece: bytes, last: bool) -> None:
        self.out.write(self.key.encrypt(_nonce(self.n, last), piece, MAGIC))
        self.n += 1

    def finish(self) -> None:
        self._seal(bytes(self.held), True)
        self.held.clear()


class Opened(io.RawIOBase):
    """What is in a locked file, read where it lies: no piece of it is ever written down unlocked."""

    def __init__(self, src: Path, phrase: str):
        self.src, self.f = src, src.open("rb")
        try:
            if self.f.read(len(MAGIC)) != MAGIC:
                raise Trouble(f"{src} is not a backup of this kind")
            self.key = _key(phrase, self.f.read(SALT))
            self.start = len(MAGIC) + SALT
            locked = src.stat().st_size - self.start
            if locked < TAG:
                raise Trouble("it is cut off at its very beginning")
            self.pieces = -(-locked // (PIECE + TAG))
            self.size, self.at, self.n, self.piece = locked - self.pieces * TAG, 0, -1, b""
            self._turn_to(0)
        except BaseException:
            self.f.close()
            raise

    def _turn_to(self, n: int) -> None:
        from cryptography.exceptions import InvalidTag
        if n == self.n:
            return
        self.f.seek(self.start + n * (PIECE + TAG))
        try:
            self.piece, self.n = self.key.decrypt(_nonce(n, n == self.pieces - 1), self.f.read(PIECE + TAG), MAGIC), n
        except InvalidTag:
            raise Trouble("the passphrase is not the one it was locked with, or the file is damaged" if n == 0 else f"it is damaged or cut off {n} MB in") from None

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.at

    def seek(self, to: int, whence: int = 0) -> int:
        self.at = max(0, to + (0, self.at, self.size)[whence])
        return self.at

    def readinto(self, into) -> int:
        if self.at >= self.size:
            return 0
        self._turn_to(self.at // PIECE)
        part = self.piece[self.at % PIECE:][:len(into)]
        into[:len(part)] = part
        self.at += len(part)
        return len(part)

    def close(self) -> None:
        self.f.close()
        super().close()


# ------------------------------------------------------------------ what goes in
def _tree(top: Path, name: str, leave: set[Path]):
    """(the file, its name in the backup) for all below; a link is not followed. A folder with nothing in it counts too: git takes a
    repository for none at all when its empty ones are gone. Who holds which lock in the state is of no use later, and one that is held can't be read."""
    for d, subs, names in os.walk(top):
        at = Path(d)
        subs[:] = [s for s in subs if s not in SKIP and at / s not in leave and not (at / s).is_symlink() and not (at / s).is_junction()]
        for n in names:
            f = at / n
            if not f.is_symlink() and f.is_file() and not (name == "state" and f.suffix == ".lock"):
                yield f, f"{name}/{f.relative_to(top).as_posix()}"
        if not subs and not names:
            yield at, f"{name}/{at.relative_to(top).as_posix()}/"


def _database(f: Path) -> bytes:
    """A database as it is at one moment, also while the body writes into it."""
    src, dst = sqlite3.connect(f"{f.as_uri()}?mode=ro", uri=True, timeout=30), sqlite3.connect(":memory:")
    try:
        src.backup(dst)
        return dst.serialize()
    finally:
        dst.close()
        src.close()


def write(to: Path, phrase: str, now: datetime | None = None) -> tuple[Path, str]:
    """(the file, what is to be said about it)."""
    home, state = paths.home(), paths.state()
    to.mkdir(parents=True, exist_ok=True)
    if to.resolve().is_relative_to(home.resolve()) or to.resolve().is_relative_to(state.resolve()):
        raise Trouble("the folder for the backups may not lie in what they are made of")
    found = [*_tree(home, "home", {home / "index"}), *_tree(state, "state", {state / "housekeeping", state / "trials"}),
             *((f, f"settings/{n}{f.name}") for n, f in zip(("", "keys-"), paths.with_keys()) if f.is_file())]
    out = to / f"agent-{now or datetime.now():%Y%m%d-%H%M%S}.backup"
    count, missed = _pack(out, phrase, found)
    said = f"{out.name}: {count:,} files, {out.stat().st_size / 1e6:,.1f} MB, read back whole"
    return out, said + (f"; NOT in it, {len(missed)} that could not be read: {', '.join([*missed.values()][:5])}" if missed else "")


def _pack(out: Path, phrase: str, found) -> tuple[int, dict[Path, str]]:
    """Lock these files, each under its name, into a new file. (how many are in it, those that are not and why)"""
    missed, count, tmp = {}, 0, out.with_name(out.name + ".part")
    try:
        with tmp.open("wb") as raw:
            only_mine(tmp)
            sealer = Sealer(raw, phrase)
            with zipfile.ZipFile(sealer, "w", zipfile.ZIP_DEFLATED, compresslevel=5, strict_timestamps=False) as z:
                for f, name in found:
                    try:
                        if re.search(r"\.db-(wal|shm|journal)$", f.name):
                            continue
                        if name.endswith("/"):
                            z.writestr(name, b"")
                            continue
                        if f.suffix == ".db":
                            z.writestr(name, _database(f))
                        else:
                            packed = ".git/objects/" in name or f.suffix in (".zip", ".gz", ".jpg", ".png", ".mp3", ".mp4", ".ogg")
                            z.write(f, name, zipfile.ZIP_STORED if packed else None)
                        count += 1
                    except (OSError, ValueError, sqlite3.Error) as e:
                        missed[f] = f"{name} ({str(e)[:80]})"
            sealer.finish()
            raw.flush()
            os.fsync(raw.fileno())
        there = look(tmp, phrase)
        if there < count:
            raise Trouble(f"only {there} of {count} files can be read back")
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return count, missed


# ------------------------------------------------------------------ the sessions
def _records() -> dict[Path, str]:
    """What the programs keep of this home's sessions outside of the home and the state, which the nightly file has: each with its name in the
    backup, which says where under your own folder it belongs."""
    from memory_mcp import sessions

    from . import engines
    home, state, mine, out = paths.home(), paths.state(), Path.home(), {}

    def name(engine: str, f: Path) -> str:
        return f"sessions/{engine}/" + (f.relative_to(mine) if f.is_relative_to(mine) else f.relative_to(f.anchor)).as_posix()
    for n in engines.NAMES:
        for top in engines.find(n).records(home):
            out |= {f: name(n, f) for f, called in _tree(top, "", set()) if not called.endswith("/")}
    out |= {f: name(e.name, f) for e, f in sessions.transcripts(home) if f not in out and not f.is_symlink()}
    return {f: called for f, called in out.items() if not f.is_relative_to(home) and not f.is_relative_to(state)}


def sessions_too() -> bool:
    return paths.ruled("AGENT_BACKUP_SESSIONS", "1").strip().lower() not in ("0", "false", "no", "off")


def unsealed(to: Path) -> dict[Path, tuple[str, int, int]]:
    """Those that are in none of the files there as they are now: (its name there, its size, when it was last changed), the oldest first."""
    from .store import read_json
    sealed, there, out = read_json(paths.state() / "sealed.json", {}), {f.name for f in to.iterdir()} if to.is_dir() else set(), {}
    for f, name in _records().items():
        try:
            st = f.stat()
        except OSError:
            continue
        size, changed, where = sealed.get(str(f), (None, None, ""))
        if (size, changed) != (st.st_size, st.st_mtime_ns) or where not in there:
            out[f] = name, st.st_size, st.st_mtime_ns
    return dict(sorted(out.items(), key=lambda kv: kv[1][2]))


def seal_sessions(to: Path, phrase: str, now: datetime | None = None, most: int = A_NIGHT) -> str:
    """One more file with what is new since the last. A session that went on since is sealed again, whole."""
    from .store import changing
    new, tonight, size = unsealed(to), {}, 0
    for f, row in new.items():
        if tonight and size + row[1] > most:
            break
        tonight[f], size = row, size + row[1]
    if not tonight:
        return "no new sessions"
    out = to / f"sessions-{now or datetime.now():%Y%m%d-%H%M%S}.backup"
    count, missed = _pack(out, phrase, [(f, row[0]) for f, row in tonight.items()])
    with changing(paths.state() / "sealed.json", {}) as sealed:
        sealed |= {str(f): [size_, changed, out.name] for f, (_, size_, changed) in tonight.items() if f not in missed}
        for gone in [f for f in sealed if not Path(f).exists()]:            # the program has deleted it; the file there still has it
            del sealed[gone]
    return (f"{out.name}: {count:,} session files, {out.stat().st_size / 1e6:,.1f} MB" + (f"; {len(new) - len(tonight):,} more in the next nights" if len(new) > len(tonight) else "")
            + (f"; NOT in it: {', '.join([*missed.values()][:5])}" if missed else ""))


def thin(to: Path, keep: int) -> int:
    """Only files of its own name, and never the newest."""
    old = sorted((f for f in to.iterdir() if NAME.fullmatch(f.name)), key=lambda f: f.name, reverse=True)[max(1, keep):]
    for f in old:
        f.unlink(missing_ok=True)
    return len(old)


# ------------------------------------------------------------------ and out again
@contextmanager
def _inside(src: Path, phrase: str):
    with Opened(src, phrase) as raw, io.BufferedReader(raw, 1 << 16) as f, zipfile.ZipFile(f) as z:
        for n in range(raw.pieces):          # all of it, and in order: what is not as it was written shows here
            raw._turn_to(n)
        yield z


def _files(z: zipfile.ZipFile) -> int:
    return sum(not n.endswith("/") for n in z.namelist())


def look(src: Path, phrase: str) -> int:
    """How many files are in it, each of them read."""
    with _inside(src, phrase) as z:
        if bad := z.testzip():
            raise Trouble(f"{bad} in it is damaged")
        return _files(z)


def restore(src: Path, phrase: str, to: Path) -> str:
    if to.exists() and any(to.iterdir()):
        raise Trouble(f"{to} is not empty; give it a folder of its own")
    with _inside(src, phrase) as z:
        to.mkdir(parents=True, exist_ok=True)
        only_mine(to)
        for info in z.infolist():
            if not (to / info.filename).resolve().is_relative_to(to.resolve()):
                raise Trouble(f"{info.filename!r} would land outside of {to}")
            z.extract(info, to)
        n = _files(z)
    return (f"{n:,} files are in {to}.\n"
            f"  home/       the agent's home: put it where AGENT_HOME says, or let AGENT_HOME say where it is\n"
            f"  state/      the runtime's state: it belongs at AGENT_STATE_DIR (usually state/ in the runtime)\n"
            f"  settings/   your .env, and the file with the keys: one belongs in the runtime, the other where AGENT_KEYS_FILE says\n"
            f"  sessions/   in a file called sessions-…: what the programs kept of its sessions, each at its path in your own folder\n"
            f"Then: python scripts/configure.py, python scripts/reindex.py, and start the agent. It must never run twice at once on the same channels.")


def nightly(phrase: str = "") -> str:
    """The night's, for body/housekeeping.py."""
    paths.look_again()
    to, phrase = paths.ruled("AGENT_BACKUP_TO"), phrase or paths.get("AGENT_BACKUP_PASSPHRASE")
    if not to:
        return "AGENT_BACKUP_TO is not set, so there is no backup"
    if len(phrase) < SHORTEST:
        raise Trouble(f"AGENT_BACKUP_PASSPHRASE is missing or shorter than {SHORTEST} characters, so no backup was made")
    folder = Path(os.path.expanduser(to))
    _, said = write(folder, phrase)
    gone = thin(folder, int(paths.ruled("AGENT_BACKUP_KEEP", "14")))
    said += f"; {gone} old one(s) removed" if gone else ""
    if not sessions_too():
        return said
    try:
        return f"{said}; {seal_sessions(folder, phrase)}"
    except (Trouble, OSError, sqlite3.Error) as e:            # the night's own file is made, and is not made again for this. body/records.py tells
        return f"{said}; THE SESSIONS ARE NOT IN IT: {str(e)[:200]}"
