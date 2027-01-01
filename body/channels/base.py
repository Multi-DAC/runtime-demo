"""What the body asks of a channel: a place where Operator and the agent write to each other.

To add one: subclass Channel, say which settings it needs, write `_hear`, `read` and `_say` (and `_put`, if it can carry
files), and name it in channels/__init__.py. docs/CHANNELS.md goes through it. Two things are the channel's to get right,
because nothing after it can: that a message counts only when it is Operator's own, and that nothing of a stranger's is
fetched or kept."""
from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

from .. import paths
from ..daylog import quoted
from ..secrets import redacted

log = logging.getLogger("body.channels")
FAULT_AFTER = 12          # refused looks in a row (about a minute) before Operator hears that nothing reaches us
PAUSE_S = 5               # after one of them
TRIES = 4                 # for one piece of a message, or one download
LIVELY_S = 300            # a conversation counts as going on for this long after its last message
LOOK_S = (3, 8)           # between two looks at a service that has to be asked: while one is going on, and otherwise
MAX_DOWNLOAD = 100 * 2 ** 20


class Refused(Exception):
    """The service answered and said no to this message. It will say so again."""


class Trouble(Exception):
    """The service answered with something that is no yes: a sign-in that ended, a fault of its own. Worth another try later."""


class Busy(Trouble):
    def __init__(self, seconds: float):
        super().__init__(f"asked to wait {seconds:.0f} s")
        self.seconds = min(max(seconds, 0), 120)


@dataclass
class Heard:
    """One message from Operator."""
    ref: str                          # its own name on the channel: what is heard twice is taken in once
    text: str = ""                    # Operator's own words, and nobody else's
    sender: str = "Operator"          # what the channel calls them
    media: list[str] = field(default_factory=list)
    about: str = ""                   # the words this one answers, when Operator pointed at a message
    passed_on: list[tuple[str, str]] = field(default_factory=list)      # (whose, what): words that Operator only forwards
    order: int | None = None          # grows within the chat, for what the body sends there too: a yes must come after its question
    proven: bool = True               # whether it is certain enough to be theirs to let a change into the runtime

    @property
    def own(self) -> bool:
        """Nothing but Operator's own words: only such a message can settle a proposal."""
        return bool(self.text.strip()) and not self.media and not self.passed_on

    def words(self) -> str:
        """All of it, as the agent reads it."""
        about = " ".join(self.about.split())
        return "\n".join([*([f"[answering: \"{about[:200]}{'…' if len(about) > 200 else ''}\"]"] if about and (self.text or self.media) else []),
                          *([self.text] if self.text.strip() else []),
                          *(f"[forwarded from {' '.join(str(who).split())[:60] or 'someone'}]\n{quoted(what)}" for who, what in self.passed_on),
                          *(f"[attached: {m}]" for m in self.media)])


class Channel:
    name = ""                          # as in AGENT_CHANNELS
    label = ""                         # what people call it
    keys: tuple[str, ...] = ()         # secrets it needs: they lie in the file for keys (paths.KEYS)
    spare: tuple[str, ...] = ()        # secrets that it can do without
    settings: tuple[str, ...] = ()     # what else it needs; who Operator is there is among these, so the .env alone says it
    optional: tuple[str, ...] = ()
    limit = 4000                       # characters in one message; a longer text goes in pieces
    file_limit = 50 * 2 ** 20
    approves = True                    # whether a yes given here can let a change into the runtime
    reaches = True                     # whether a message gets to somebody who is not looking
    how = ""                           # for the setup: where the keys come from
    asks: dict[str, str] = {}          # and what it asks for each setting
    records = False                    # whether it puts what it says into the record itself (State.said)
    once = False                       # whether the service drops a second copy that carries the same mark, so that a try can be repeated

    def __init__(self, have: dict[str, str], state_dir: Path, media_dir: Path | None = None, whisper_model: str | None = "small"):
        self.have = have
        self.state_dir = state_dir
        self.media_dir = media_dir or state_dir / "media"
        self.whisper_model = whisper_model
        self.client = httpx.Client(timeout=httpx.Timeout(40.0, connect=15.0))
        self.inbound_fault: str | None = None     # raised once when nothing can be heard for a while
        self.inbound_ok_again = False             # raised once when it can again
        self._fault_streak = 0
        self._faulted = False
        self._lively = time.monotonic()
        self.strangers: set[str] = set()

    @classmethod
    def missing(cls, have: dict[str, str]) -> list[str]:
        """What it still needs."""
        return [k for k in (*cls.keys, *cls.settings) if not have.get(k)]

    def check(self) -> str:
        """Ask the service whether all is as it should be. What it is connected as, in a few words; Trouble or Refused says what is wrong."""
        return "set"

    def learn(self, raw) -> dict[str, str]:
        """Settings that Operator can't be asked for, from the message that showed the setup who they are."""
        return {}

    def ask(self, method: str, url: str, **more) -> dict:
        """One question to a service that answers in JSON and says by the status what is wrong."""
        r = self.client.request(method, url, **more)
        if r.status_code >= 500:
            r.raise_for_status()                         # its own trouble, and it passes
        data = r.json() if r.content else {}
        if r.status_code == 429:
            raise Busy(float(r.headers.get("retry-after") or data.get("retry_after") or data.get("retry_after_ms", 3000) / 1000))
        if r.status_code >= 400:
            raise (Refused if r.status_code in (400, 403, 413) else Trouble)(
                f"{data.get('message') or data.get('error') or 'no reason given'} (status {r.status_code})")
        return data

    # ---------------------------------------------------------------- inbound
    def listen(self, mark: str | None) -> list[tuple[str, object]]:
        """What has come since `mark`, oldest first, each with the mark to keep once it is taken in; one that holds None is only
        such a mark. Waits a while for something to come. Never raises: a service that is away is looked at again."""
        try:
            got = self._hear(mark)
        except Exception as e:  # noqa: BLE001 — whatever it is, Operator can't be heard, and that is what has to be said
            why = redacted(f"{type(e).__name__}: {e}" if not isinstance(e, (Trouble, Refused)) else str(e))
            log.warning("%s can't be heard: %s", self.label, why)
            self._note_fault(why)
            time.sleep(e.seconds if isinstance(e, Busy) else PAUSE_S)
            return []
        self._note_healthy()
        if any(raw is not None for _, raw in got):
            self._lively = time.monotonic()
        return got

    def rest(self) -> None:
        """Between two looks at a service that doesn't say by itself when something has come."""
        time.sleep(LOOK_S[0] if time.monotonic() - self._lively < LIVELY_S else LOOK_S[1])

    def _hear(self, mark: str | None) -> list[tuple[str, object]]:
        raise NotImplementedError

    def read(self, raw) -> Heard | None:
        """What was heard as a message of Operator's, or None when it is not that."""
        raise NotImplementedError

    def from_operator(self, raw) -> bool:
        """Whether it is from them at all: one that `read` breaks on may be quoted in the log only then."""
        return False

    def stranger(self, who: str) -> None:
        if who not in self.strangers and len(self.strangers) < 1000:       # once each: they may write a great deal
            self.strangers.add(who)
            log.warning("messages from %s on %s are ignored: that is not Operator's own chat with this agent", who[:80], self.label)

    def _note_fault(self, description: str) -> None:
        """One refusal is usually nothing; a streak of them means nothing can reach us."""
        self._fault_streak += 1
        if self._fault_streak >= FAULT_AFTER and not self._faulted:
            self._faulted = True
            self.inbound_fault = description

    def _note_healthy(self) -> None:
        self._fault_streak = 0
        if self._faulted:
            self._faulted = False
            self.inbound_ok_again = True

    def reclaim(self, fault: str) -> str:
        """Try to put right what `fault` describes. What was done, or ""."""
        return ""

    # ---------------------------------------------------------------- outbound. None of these raises
    def send(self, text: str) -> tuple[bool, str]:
        """(whether it went, what to say of that). A long text goes in pieces; the words name how many of them arrived."""
        return self._deliver(text)[:2]

    def tell(self, text: str, answers: tuple[str, ...] = ()) -> int | None:
        """Send something that counts only if it has arrived: its place in the chat (Heard.order), or None. `answers`: what
        Operator may say to it, for a channel that can offer them as buttons."""
        ok, _, order = self._deliver(text, answers)
        return order if ok else None

    def typing(self) -> None:
        """Show that an answer is being written, where the service can show that."""

    def send_file(self, path: Path, caption: str = "", kind: str | None = None) -> tuple[bool, str]:
        path = Path(path)
        if not path.is_file():
            return False, f"no such file: {path}"
        if any(f.exists() and path.samefile(f) for f in paths.with_keys()):
            return False, "that file holds the body's keys, or its settings; it is not sent anywhere"
        size = path.stat().st_size
        if size > self.file_limit:
            return False, f"{path.name} is {size / 2 ** 20:.1f} MB; {self.label} takes {self.file_limit // 2 ** 20} MB"
        try:
            self._put(path, caption.strip(), (kind or "").strip().lower())
        except Exception as e:  # noqa: BLE001
            log.warning("a file did not go to %s: %s", self.label, redacted(str(e)))
            return False, redacted(str(e) or repr(e))
        return True, f"{path.name} sent ({size / 1024:.0f} KB)"

    def speak(self, text: str, folder: Path, voice: str) -> str:
        """The same words in the agent's voice. What became of it, or "" when there is nothing to say aloud."""
        try:
            from ..voice import speech_text, synthesize
            spoken = speech_text(text)
            if not spoken:
                return ""
            ok, detail = self.send_file(synthesize(spoken, folder, voice), kind="voice")
            return " + voice" if ok else f" (voice failed: {detail})"
        except Exception as e:  # noqa: BLE001
            log.warning("speaking failed: %s", e)
            return f" (voice failed: {e})"

    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        """One piece of a message. Its place in the chat, or None when the service doesn't say. Raises Refused, Busy or Trouble,
        and lets httpx's own errors through."""
        raise NotImplementedError

    def _put(self, path: Path, caption: str, kind: str) -> None:
        raise Refused(f"{self.label} can't carry files here")

    def _deliver(self, text: str, answers: tuple[str, ...] = ()) -> tuple[bool, str, int | None]:
        """(whether it went, what to say of that, the place of its last piece when the service has confirmed them all)."""
        text = (text or "").strip()
        if not text:
            return False, "empty message", None
        sent, order, sure, pieces = 0, None, True, chunks(text, self.limit)
        for n, piece in enumerate(pieces):
            mark = uuid.uuid4().hex[:24]
            for attempt in range(TRIES):
                try:
                    order = self._say(piece, mark, answers if n == len(pieces) - 1 else ())
                    sent += 1
                    break
                except httpx.ReadTimeout as e:
                    if self.once:
                        continue
                    # The request went out whole; the service usually has it and only the answer was slow.
                    # Trying again could send the same message twice, so it counts as sent.
                    log.warning("%s: no answer after the message was sent (%s); counted as delivered", self.label, e)
                    sent, sure = sent + 1, False
                    break
                except Busy as e:
                    time.sleep(e.seconds + 1)
                except Refused as e:
                    log.warning("NOT sent on %s: %s (after %d chunk(s))", self.label, redacted(str(e)), sent)
                    return False, redacted(f"refused: {e} (after {sent} chunk(s))"), None
                except Trouble as e:
                    log.warning("NOT sent on %s: %s (after %d chunk(s))", self.label, redacted(str(e)), sent)
                    return False, redacted(f"{e} (after {sent} chunk(s))"), None
                except (httpx.HTTPError, ValueError, OSError) as e:
                    log.warning("%s, try %d: %s", self.label, attempt + 1, redacted(str(e)))
                    time.sleep(2 * (attempt + 1))
            else:
                log.warning("NOT sent on %s: gave up after retries (after %d chunk(s))", self.label, sent)
                return False, f"gave up after retries (after {sent} chunk(s))", None
        self._lively = time.monotonic()
        log.info("sent on %s: %d chunk(s): %s", self.label, sent, text[:120].replace("\n", " "))
        return True, f"{sent} message(s)", order if sure else None

    # ---------------------------------------------------------------- files that came
    def take_file(self, label: str, fetch, name: str | None, ending: str = "", spoken: bool = False) -> str:
        """Save what `fetch()` yields in pieces, and say where it is, with what is said in it when it is a recording. Never raises:
        what can't be fetched is said in the message. Links stall for tens of seconds now and then, so it is tried a few times."""
        for attempt in range(TRIES):
            try:
                path = self._save(label, fetch(), name, ending)
                break
            except Exception as e:  # noqa: BLE001
                why = redacted(str(e) or repr(e))
                log.warning("a file from %s, try %d: %s", self.label, attempt + 1, why)
                if attempt == TRIES - 1 or isinstance(e, Refused):
                    return f"{file_name(name) or label}, which could not be fetched: {why}"
                time.sleep(2 * (attempt + 1))
        if not spoken:
            return str(path)
        said = self._listen_to(path)
        return f"{path} — transcribed: \"{said}\"" if said else f"{path} (a recording; it could not be turned into text)"

    def _save(self, label: str, pieces: Iterator[bytes], name: str | None, ending: str) -> Path:
        folder = self.media_dir / datetime.now().strftime("%Y-%m-%d")
        folder.mkdir(parents=True, exist_ok=True)
        dest, size = free(folder / (file_name(name) or f"{label}_{datetime.now():%H%M%S}{ending}")), 0
        try:
            with dest.open("wb") as fh:
                for piece in pieces:
                    size += len(piece)
                    if size > MAX_DOWNLOAD:
                        raise Refused(f"it is larger than {MAX_DOWNLOAD // 2 ** 20} MB")
                    fh.write(piece)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return dest

    def download(self, url: str, headers: dict[str, str] | None = None) -> Iterator[bytes]:
        with self.client.stream("GET", url, headers=headers or {}) as r:
            r.raise_for_status()
            yield from r.iter_bytes()

    def _listen_to(self, path: Path) -> str:
        if not self.whisper_model:
            return ""
        from .. import transcribe
        return transcribe.transcribe(path, size=self.whisper_model) if transcribe.available() else ""


class Spool:
    """For a service that gives each message once: what came is on disk before anything else happens with it, and stays there
    until the body has taken it in."""

    def __init__(self, file: Path):
        from ..store import Kept
        # The numbers begin at the clock: if the file is lost, those that come after it must still be higher than the last that was taken in.
        self.file = Kept(file, {"next": time.time_ns() // 1000, "rows": []}, self._join)

    @staticmethod
    def _join(found: dict, have: dict) -> dict:
        """A file that could be read only after something had come: what it holds is older."""
        n = found.get("next") or have["next"]
        return {"next": n + len(have["rows"]), "rows": found.get("rows", []) + [[n + i, raw] for i, (_, raw) in enumerate(have["rows"])]}

    def add(self, raws: list) -> None:
        for raw in raws:
            self.file.data["rows"].append([self.file.data["next"], raw])
            self.file.data["next"] += 1
        if raws:
            self.file.save()

    def after(self, mark: str | None) -> list[tuple[str, object]]:
        rows = self.file.data["rows"]
        left = [r for r in rows if mark is None or r[0] > int(mark)]
        if len(left) != len(rows):
            self.file.data["rows"] = left
            self.file.save()
        return [(str(n), raw) for n, raw in left]


# ------------------------------------------------------------------ small things
def not_answered(rows: list, mine) -> list:
    """Of the last messages, oldest first: those after the agent's own last one. That is where a channel begins on which nothing
    was heard yet, so what Operator wrote before the body ran is not lost, and what they wrote to another program is not dug up."""
    last = max((n for n, row in enumerate(rows) if mine(row)), default=-1)
    return rows[last + 1:]


def file_name(sent: str | None) -> str:
    """The name a file came with, as one that is safe to give it: no folders, nothing a system reads as something else."""
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", re.split(r"[\\/]", sent or "")[-1]).strip(". ")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = f"_{name}"
    stem, dot, ending = name.rpartition(".")
    return f"{stem[:100]}.{ending[:15]}" if dot and stem else name[:115]


def free(p: Path) -> Path:
    """This path, or the next that no file has: two photos can come in one second, and two files can have one name."""
    n, out = 2, p
    while out.exists():
        out, n = p.with_name(f"{p.stem}_{n}{p.suffix}"), n + 1
    return out


SENT = re.compile(r"\(after (\d+) chunk\(s\)\)")           # how a message that stopped halfway says how far it got


def chunks(text: str, cap: int) -> list[str]:
    if len(text) <= cap:
        return [text]
    out, buf = [], ""
    for para in text.split("\n\n"):
        if len(buf) + len(para) + 2 > cap and buf:
            out.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}" if buf else para
        while len(buf) > cap:
            cut = buf.rfind("\n", 0, cap)
            cut = cut if cut > cap // 2 else cap
            out.append(buf[:cut])
            buf = buf[cut:].lstrip("\n")
    if buf:
        out.append(buf)
    return out
