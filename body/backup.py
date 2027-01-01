"""The agent in one locked file: its home, the body's state, the settings and the keys. scripts/backup.py is how a person uses it.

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
NAME = re.compile(r"agent-\d{8}-\d{6}\.backup")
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
    repository for none at all when its empty ones are gone."""
    for d, subs, names in os.walk(top):
        at = Path(d)
        subs[:] = [s for s in subs if s not in SKIP and at / s not in leave and not (at / s).is_symlink() and not (at / s).is_junction()]
        for n in names:
            f = at / n
            if not f.is_symlink() and f.is_file():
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
    out, missed, count = to / f"agent-{now or datetime.now():%Y%m%d-%H%M%S}.backup", [], 0
    tmp = out.with_name(out.name + ".part")
    try:
        with tmp.open("wb") as raw:
            only_mine(tmp)
            sealer = Sealer(raw, phrase)
            with zipfile.ZipFile(sealer, "w", zipfile.ZIP_DEFLATED, compresslevel=5, strict_timestamps=False) as z:
                found = [*_tree(home, "home", {home / "index"}), *_tree(state, "state", {state / "housekeeping", state / "trials"}),
                         *((f, f"settings/{n}{f.name}") for n, f in zip(("", "keys-"), paths.with_keys()) if f.is_file())]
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
                        missed.append(f"{name} ({str(e)[:80]})")
            sealer.finish()
            raw.flush()
            os.fsync(raw.fileno())
        there = look(tmp, phrase)
        if there < count:
            raise Trouble(f"only {there} of {count} files can be read back")
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    said = f"{out.name}: {count:,} files, {out.stat().st_size / 1e6:,.1f} MB, read back whole"
    return out, said + (f"; NOT in it, {len(missed)} that could not be read: {', '.join(missed[:5])}" if missed else "")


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
            f"  state/      the body's state: it belongs at AGENT_STATE_DIR (usually state/ in the runtime)\n"
            f"  settings/   your .env, and the file with the keys: one belongs in the runtime, the other where AGENT_KEYS_FILE says\n"
            f"Then: python scripts/configure.py, python scripts/reindex.py, and start the body. Two bodies must not live at once on one home's channels.")


def nightly() -> str:
    """The night's, for body/housekeeping.py."""
    to, phrase = paths.ruled("AGENT_BACKUP_TO"), paths.get("AGENT_BACKUP_PASSPHRASE")
    if not to:
        return "AGENT_BACKUP_TO is not set, so there is no backup"
    if len(phrase) < SHORTEST:
        raise Trouble(f"AGENT_BACKUP_PASSPHRASE is missing or shorter than {SHORTEST} characters, so no backup was made")
    folder = Path(os.path.expanduser(to))
    _, said = write(folder, phrase)
    gone = thin(folder, int(paths.ruled("AGENT_BACKUP_KEEP", "14")))
    return said + (f"; {gone} old one(s) removed" if gone else "")
