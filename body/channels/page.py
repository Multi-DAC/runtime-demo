"""A page on this computer: the whole conversation from every channel, the proposals with what each would change, the day's
plan, what the agent remembers and has learnt to do, how it is, and what can be set. It is also the door for programs: a bridge to another messenger, or something that
calls the agent (docs/CHANNELS.md).

It listens on this computer's own address only. That keeps the network out, and not the programs that run here, the agent's
own commands among them. So whoever wants to speak as Operator signs in with a passphrase, of which the body keeps only a
scrypt digest. What comes with the key for programs is read like any message, and no yes in it counts."""
from __future__ import annotations

import base64
import difflib
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .. import approvals, exam, orders, overview, paths, proposals, settings, skills, store
from ..state import State
from .base import Channel, Heard, Spool, Trouble

log = logging.getLogger("body.channels")
PORT = 8377
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/page.js": ("page.js", "text/javascript; charset=utf-8"),
         "/page.css": ("page.css", "text/css; charset=utf-8"), "/icon.svg": ("icon.svg", "image/svg+xml")}
RULES = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; form-action 'none'; "
         "base-uri 'none'; frame-ancestors 'none'")
WAIT_S = 25
SIGNED_IN_S = 12 * 3600
TRIES, LOCKED_S = 5, 30                # wrong passphrases before each further one has to wait, and how long
MAX_WORDS, MAX_FILE = 256 * 2 ** 10, 50 * 2 ** 20
SHOWN = 100                            # messages, when the page opens
EVENT = re.compile(r"[\w.-]{1,40}")
MAX_EVENT, EVENTS_WAITING = 20_000, 20
COST = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 2 ** 27}


def sealed(passphrase: str) -> str:
    """What is kept of a passphrase."""
    salt = secrets.token_bytes(16)
    return "$".join(["scrypt", *(base64.urlsafe_b64encode(x).decode() for x in (salt, hashlib.scrypt(passphrase.encode(), salt=salt, **COST)))])


def fits(passphrase: str, seal: str) -> bool:
    try:
        _, salt, want = seal.split("$")
        return hmac.compare_digest(hashlib.scrypt(passphrase.encode(), salt=base64.urlsafe_b64decode(salt), **COST), base64.urlsafe_b64decode(want))
    except ValueError:
        return False


def now_us() -> int:
    return time.time_ns() // 1000


class Page(Channel):
    name, label = "page", "Local page"
    keys, spare = ("AGENT_PAGE_SECRET",), ("AGENT_PAGE_KEY",)
    optional = ("AGENT_PAGE_PORT", "AGENT_PAGE_HOSTS")
    limit = 10 ** 6
    file_limit = 10 ** 10              # it stays where it is
    reaches = False
    records = True

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.spool = Spool(self.state_dir / "page_heard.json")
        self.came = threading.Condition()
        self.server: ThreadingHTTPServer | None = None
        self.signed_in: dict[str, float] = {}            # token -> until when. Only in memory: a new body asks again
        self.wrong, self.not_before, self.trying = 0, 0.0, threading.Lock()
        self.last, self.placing = 0, threading.Lock()
        self.finder = _Finder()

    @property
    def port(self) -> int:
        return int(self.have.get("AGENT_PAGE_PORT") or PORT)

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1] if self.server else self.port}"

    def check(self) -> str:
        return self.address

    # ---------------------------------------------------------------- as a channel
    def _hear(self, mark):
        if self.server is None:
            self._open()
        with self.came:
            got = self.spool.after(mark)
            if not got:
                self.came.wait(WAIT_S)
                got = self.spool.after(mark)
        return got

    def _open(self) -> None:
        try:
            self.server = _Server(("127.0.0.1", self.port), _door(self))
        except OSError as e:
            raise Trouble(f"port {self.port} can't be had ({e.strerror or e}); set AGENT_PAGE_PORT to another, or end what uses it") from None
        threading.Thread(target=self.server.serve_forever, name="page", daemon=True).start()
        log.info("the page is at %s", self.address)

    def close(self) -> None:
        self.finder.close()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def from_operator(self, raw) -> bool:
        return True                    # nobody else gets this far

    def read(self, raw) -> Heard | None:
        return Heard(ref=str(raw["at"]), text=raw.get("text") or "", media=raw.get("media") or [], order=raw["at"], proven=bool(raw.get("proven")))

    def place(self) -> int:
        """The next place in the conversation here. No two have the same, though the clock may stand still between them."""
        with self.placing:
            self.last = max(now_us(), self.last + 1)
            return self.last

    def hear(self, text: str, media: list[str], proven: bool, saw: tuple[str, str] | None = None) -> int | None:
        """On disk before the page is told that it went. `saw`: a proposal that this is an answer to, and the mark of what was shown of it
        (`show`); None when something else lies there by now. Its place is taken first, so what changes from here on comes after the answer."""
        with self.came:
            at = self.place()
            if saw and self.mark_of(saw[0]) != saw[1]:
                return None
            self.spool.add([{"at": at, "text": text, "media": media, "proven": proven}])
            self.came.notify_all()
        return at

    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        with State(self.state_dir) as db:
            db.said(self.name, piece)
        return self.place()

    def _put(self, path: Path, caption: str, kind: str) -> None:
        with State(self.state_dir) as db:
            db.said(self.name, caption, str(path))

    # ---------------------------------------------------------------- who is there
    def enter(self, passphrase: str) -> str | None:
        """A token for the one who knows the passphrase. Raises Trouble when it has been wrong too often."""
        with self.trying:              # one at a time, or many at once would all be tried before the first is counted
            if time.monotonic() < self.not_before:
                raise Trouble(f"too many wrong tries; wait {LOCKED_S} seconds")
            if not fits(passphrase, self.have["AGENT_PAGE_SECRET"]):
                self.wrong += 1
                if self.wrong >= TRIES:
                    self.not_before = time.monotonic() + LOCKED_S
                    log.warning("the page's passphrase has been wrong %d times", self.wrong)
                return None
            self.wrong = 0
        token = secrets.token_urlsafe(32)
        self.signed_in = {t: until for t, until in self.signed_in.items() if until > time.time()} | {token: time.time() + SIGNED_IN_S}
        return token

    def who(self, token: str) -> str:
        """"operator", "program", or "" for nobody."""
        if not token:
            return ""
        if any(hmac.compare_digest(token.encode(), t.encode()) and until > time.time() for t, until in list(self.signed_in.items())):
            return "operator"
        key = self.have.get("AGENT_PAGE_KEY") or ""
        return "program" if len(key) >= 20 and hmac.compare_digest(token.encode(), key.encode()) else ""

    # ---------------------------------------------------------------- what it shows
    def conversation(self, heard: int | None, said: int | None) -> dict:
        """What was written after these two places, from every channel, in order; the last of it when there are none."""
        from . import label
        with State(self.state_dir) as db:
            a = db.conn.execute("SELECT id, received AS at, channel, text FROM inbox WHERE id > ? ORDER BY id DESC LIMIT ?", (heard or 0, SHOWN)).fetchall()
            b = db.conn.execute("SELECT id, at, channel, text, file FROM said WHERE id > ? ORDER BY id DESC LIMIT ?", (said or 0, SHOWN)).fetchall()
        rows = [{"key": f"h{r['id']}", "at": r["at"], "who": "operator", "on": label(r["channel"]), "text": r["text"]} for r in a]
        for r in b:
            body = (r["text"] or "").startswith("[runtime]")
            rows.append({"key": f"s{r['id']}", "at": r["at"], "who": "body" if body else "agent", "on": label(r["channel"]),
                         "text": r["text"].removeprefix("[runtime]").strip() if body else r["text"], "file": Path(r["file"]).name if r["file"] else ""})
        return {"rows": sorted(rows, key=lambda r: (r["at"], r["key"][0], int(r["key"][1:]))), "heard": max([heard or 0, *(r["id"] for r in a)]),
                "said": max([said or 0, *(r["id"] for r in b)]), "busy": self.busy()}

    def busy(self) -> str:
        try:
            beat = store.read_json(self.state_dir / "heartbeat.json", {})
            fresh = datetime.now() - datetime.fromisoformat(beat["ts"]) < timedelta(minutes=5)
            return str(beat.get("busy") or "") if fresh else ""
        except (OSError, KeyError, ValueError):
            return ""

    def sent_file(self, key: str) -> Path | None:
        """Only what the agent has sent can be fetched, by the number of its message."""
        if not re.fullmatch(r"s\d{1,12}", key):
            return None
        with State(self.state_dir) as db:
            r = db.conn.execute("SELECT file FROM said WHERE id = ?", (int(key[1:]),)).fetchone()
        p = Path(r["file"]) if r and r["file"] else None
        return p if p and p.is_file() else None

    def proposals(self) -> list[dict]:
        folder = paths.home() / "proposals" / "runtime"
        rows = []
        for p in sorted(folder.glob("*.md")) if folder.is_dir() else []:
            text = p.read_text(encoding="utf-8", errors="replace")
            rows.append({"id": p.stem, "title": text.partition("\n")[0].lstrip("# ").strip(), "status": proposals.status_of(p),
                         "files": len(approvals.carried(folder / p.stem))})
        return rows

    @staticmethod
    def _proposal(pid: str) -> Path | None:
        p = proposals.find(paths.home(), pid)
        return p if p and p.parent == paths.home() / "proposals" / "runtime" else None

    def mark_of(self, pid: str) -> str:
        """Of its words and of every file that it carries, as they are now."""
        if not (p := self._proposal(pid)):
            return ""
        return hashlib.sha256(p.read_bytes() + approvals.digest(p.parent / pid).encode()).hexdigest()

    def show(self, pid: str) -> dict | None:
        """One proposal with all that it would change. From here on a yes to it counts on this page, for exactly this: the page sends the mark back with
        the yes, since what is told last, perhaps in the chat behind it, need not be what Operator has before them."""
        if not (p := self._proposal(pid)):
            return None
        folder, told = p.parent / pid, []
        seen, text = self.mark_of(pid), p.read_text(encoding="utf-8", errors="replace")
        changes = [{"name": visible(n), "watched": approvals.watched(n), "lines": _changes(paths.runtime() / n, folder / n)} for n in approvals.carried(folder)]
        approvals.tell(self.state_dir, pid, folder, lambda text, _: told.append(text) or (self.name, self.place()), "You have it before you.")
        if self.mark_of(pid) != seen:
            return None                # it was written to at this moment: what is shown must be what is approved
        return {"id": pid, "status": proposals.status_of(p), "text": visible(text), "told": told[0], "changes": changes, "seen": seen}

    def plan(self) -> dict:
        """The day's drives, what the agent wants to be woken for, and the last breaths."""
        from ..config import load
        from ..scheduler import Scheduler, describe_event
        cfg = load()
        today = datetime.now().date().isoformat()
        rows = {d.name: d for d in Scheduler.listed([cfg.drives_file, cfg.home / "drives.json"])}
        with State(self.state_dir) as db:
            held = orders.held(db, datetime.now())
            fired = {name: status for name, _, status in db.fired_today(today)}
            breaths = [dict(r) for r in db.conn.execute("SELECT ended, kind, label, model, turns, output_tokens FROM breaths ORDER BY id DESC LIMIT 30")]
        try:
            wakes = [w for w in store.read_json(self.state_dir / "wakeups.json", []) if isinstance(w, dict)]
        except OSError:
            wakes = []
        return {"drives": [{"name": d.name, "at": d.at, "kind": d.kind, "today": datetime.now().weekday() in d.days and (not d.dom or d.dom == datetime.now().day),
                            "status": fired.get(d.name, "")} for d in sorted(rows.values(), key=lambda d: d.at)],
                "wakes": [{"id": w.get("id"), "at": w.get("at"), "note": str(w.get("note") or w.get("event") or "")[:300],
                           "on": describe_event(w["on"]) if w.get("on") else "", "every": w.get("every_min") or 0} for w in wakes],
                "breaths": breaths, "busy": self.busy(), "held": held}

    def memories(self, query: str) -> list[dict]:
        """What is found for it, as the agent finds it; the newest memories when nothing is asked."""
        from memory_mcp import index
        if query.strip():
            found = self.finder.search(query, 20)
        else:
            conn = index.connect()
            try:
                found = [dict(r) for r in conn.execute("SELECT source, ref, date, time, kind, text FROM docs WHERE source='item' AND kind NOT IN "
                                                       "('faded','expansion','faded expansion') ORDER BY date DESC, time DESC LIMIT 50")]
            finally:
                conn.close()
        rows = []
        for r in found:
            it = index.item(r["ref"]) if r["source"] == "item" else {}
            rows.append({"ref": r["ref"], "at": f"{r['date'] or ''} {(r['time'] or '')[:5]}".strip(), "kind": r["kind"], "own": bool(it),
                         "text": it.get("content") or r.get("snip") or r.get("text") or "", "origin": index.origin(it), "later": r.get("superseded_by") or ""})
        return rows

    def mend(self, what: str, ref: str, text: str) -> str:
        """Operator's hand in the memory: a thing to keep, a correction, one that may fade, one that is erased. Returns what was done."""
        from memory_mcp import index
        said = {"at": datetime.now().isoformat(timespec="seconds"), "channel": self.name, "words": text}
        if what == "keep" and text:
            done = f"{index.remember(text, learned_from='Operator, on the page', said=said)} kept"
        elif not index.item(ref):
            return ""
        elif what == "correct" and text:
            new = index.remember(text, kind=index.item(ref).get("type") or "note", learned_from="Operator, on the page", said=said, supersedes=[ref])
            done = f"{ref} corrected: see {new}"
        elif what == "fade":
            index.forget(ref, "by Operator, on the page")
            done = f"{ref} fades"
        elif what == "erase":
            index.erase(ref)
            done = f"{ref} erased"
        else:
            return ""
        return self._note(f"memory: by Operator, on the page: {done}", done)

    def skill(self, what: str, name: str) -> str:
        """Operator takes a draft, puts a skill aside or brings one back. Returns what was done, "" when there is none of that name."""
        home = paths.home()
        if what == "take":
            try:
                done = f"{skills.keep(home, name)[0].name} taken" if name in {d.name for d in skills.drafts(home)} else ""
            except skills.No as e:
                raise _No(409, str(e)) from None
        else:
            to = {"aside": skills.put_aside, "back": skills.bring_back}.get(what, lambda home, name: None)(home, name)
            done = f"{name} {'put aside' if what == 'aside' else 'brought back'}" if to else ""
        return done and self._note(f"skills: by Operator, on the page: {done}", done)

    def set(self, what: str, which: str, value: str) -> str:
        try:
            done = overview.set_(self.state_dir, paths.home(), what, which, value)
        except settings.Unfit as e:
            raise _No(400, str(e)) from None
        return self._note(f"settings: by Operator, on the page: {done}", done)

    @staticmethod
    def _note(line: str, done: str) -> str:
        from .. import daylog
        daylog.append("body", line)
        return done

    def event(self, name: str, text: str) -> str:
        """Something outside calls the agent. It is woken with what came, marked as nobody's instruction."""
        with store.changing(self.state_dir / "wakeups.json", []) as items:
            if sum(1 for w in items if isinstance(w, dict) and w.get("event")) >= EVENTS_WAITING:
                raise Trouble("too many events are waiting")
            taken = {w.get("id") for w in items if isinstance(w, dict)}
            wid = next(i for i in (f"e{secrets.token_hex(2)}" for _ in range(1000)) if i not in taken)
            items.append({"id": wid, "at": datetime.now().isoformat(timespec="minutes"), "event": name, "note": text[:MAX_EVENT]})
        return wid


class _Finder:
    """The search by meaning, in a process of its own as the agent's tools have it, for as long as somebody searches here."""
    REST_S = 300

    def __init__(self):
        self.one_at_a_time, self.worker, self.end = threading.Lock(), None, None

    def search(self, query: str, k: int) -> list[dict]:
        from memory_mcp import dense_client, embed, index
        with self.one_at_a_time:
            if self.end:
                self.end.cancel()
            if self.worker is None or getattr(self.worker, "failed", None):
                there = embed.read_stamp(index.DB.parent)
                self.worker = dense_client.start(index.DB.parent, index.DB) if there else dense_client.Lexical("no vectors here")
            embed.REMOTE = self.worker               # without it, a search would load the models into the body
            self.end = threading.Timer(self.REST_S, self.close)
            self.end.daemon = True
            self.end.start()
            index.catch_up()
            return index.search(query, k=k)

    def close(self) -> None:
        with self.one_at_a_time:
            if (proc := getattr(self.worker, "proc", None)) is not None:
                proc.kill()
            self.worker = None


def visible(text: str) -> str:
    """With every character that is not seen spelled out. One of them can turn a line round, so that it reads as something else than it does."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp") else f"<U+{ord(c):04X}>" for c in text)


def _changes(old: Path, new: Path) -> list[str]:
    def lines(p: Path) -> list[str] | None:
        if not p.is_file():
            return []
        try:
            return p.read_bytes().decode("utf-8").removesuffix("\n").split("\n")          # at nothing else: what splits a line for one program doesn't for another
        except UnicodeDecodeError:
            return None
    a, b = lines(old), lines(new)
    if a is None or b is None:
        return [f"(not text: {new.stat().st_size} bytes, sha256 {hashlib.sha256(new.read_bytes()).hexdigest()})"]
    found = difflib.unified_diff(a, b, "as it is" if old.is_file() else "(no such file yet)", "as it would be", lineterm="", n=3)
    return [visible(ln.removesuffix("\r")) for ln in found] or ["(no difference)"]


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"            # on Windows it would let another program take the same port

    def handle_error(self, request, client_address):
        log.debug("a browser went away in the middle of a request", exc_info=True)        # not onto the body's console


class _No(Exception):
    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status = status


def _door(page: Page) -> type[BaseHTTPRequestHandler]:
    class Door(BaseHTTPRequestHandler):
        protocol_version, server_version, sys_version, timeout = "HTTP/1.1", "agent", "", 90

        def log_message(self, form, *args):
            log.debug("page: " + form, *args)

        def do_GET(self):
            self._take("GET")

        def do_POST(self):
            self._take("POST")

        def _take(self, method: str) -> None:
            self.taken = False
            try:
                at = urlsplit(self.path)
                self._is_for_us()
                if method == "GET" and at.path in FILES:
                    name, kind = FILES[at.path]
                    return self._give(200, (Path(__file__).parent / "page_files" / name).read_bytes(), kind)
                ask = {k: v[0] for k, v in parse_qs(at.query).items()}
                answer = self._route(method, at.path, ask)
                if isinstance(answer, Path):
                    return self._give_file(answer)
                self._give(200, json.dumps(answer, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            except _No as e:
                self._give(e.status, json.dumps({"error": str(e)}).encode(), "application/json; charset=utf-8")
            except (ConnectionError, TimeoutError):
                self.close_connection = True
            except Exception as e:  # noqa: BLE001
                log.exception("the page could not answer %s", method)
                self._give(500, json.dumps({"error": f"{type(e).__name__}; the runtime's log (state/body.log) has more"}).encode(), "application/json; charset=utf-8")

        def _is_for_us(self) -> None:
            """Under its own name only. Else a page on the web could give this address a name of its own and talk to it."""
            host, here = (self.headers.get("Host") or "").lower(), self.server.server_address[1]
            more = {h.strip().lower() for h in (page.have.get("AGENT_PAGE_HOSTS") or "").split(",") if h.strip()}
            if host not in {f"127.0.0.1:{here}", f"localhost:{here}"} | more:
                raise _No(421, "this address is not served here; AGENT_PAGE_HOSTS can name others")
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc.lower() != host:
                raise _No(403, "that comes from another page")
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length") or []) > 1:
                self.close_connection = True                        # two readings of where a request ends let one hide in another
                raise _No(411, "say how long it is, once")

        def _route(self, method: str, path: str, ask: dict):
            if (method, path) == ("POST", "/api/enter"):
                try:
                    token = page.enter(str(self._json().get("passphrase") or ""))
                except Trouble as e:
                    raise _No(429, str(e)) from None
                if not token:
                    raise _No(401, "that is not it")
                return {"token": token}
            who = page.who((self.headers.get("Authorization") or "").removeprefix("Bearer ").strip())
            if not who:
                raise _No(401, "sign in first")
            if method == "GET" and path == "/api/chat":
                return self._chat(ask)
            if method == "GET" and path == "/api/file":
                if not (p := page.sent_file(ask.get("key", ""))):
                    raise _No(404, "there is no such file, or it is gone")
                return p
            if method == "POST" and path == "/api/say":
                got = self._json()
                if not (text := str(got.get("text") or "")).strip():
                    raise _No(400, "there are no words in it")
                saw = (str(got["of"]), str(got.get("seen") or "")) if got.get("of") else None
                if not (at := page.hear(text, [], who == "operator", saw)):
                    raise _No(409, "it has changed since it was shown to you, and your answer was not sent; look at it again")
                return {"at": at}
            if method == "POST" and path == "/api/file":
                name, body = unquote(self.headers.get("X-Name") or "file"), self._body(MAX_FILE)
                spoken = (self.headers.get("Content-Type") or "").startswith("audio/")
                return {"at": page.hear("", [page.take_file("file", lambda: iter([body]), name, spoken=spoken)], who == "operator")}
            if method == "POST" and (name := path.removeprefix("/event/")) != path:
                if not EVENT.fullmatch(name):
                    raise _No(400, "an event's name has up to 40 letters, digits, dots and dashes")
                try:
                    return {"id": page.event(name, self._body(MAX_EVENT * 4).decode("utf-8", "replace"))}
                except (Trouble, OSError) as e:
                    raise _No(503, str(e)) from None
            if who != "operator":
                raise _No(403, "the key for programs doesn't open this")
            return self._for_operator(method, path, ask)

        def _for_operator(self, method: str, path: str, ask: dict):
            if (method, path) == ("POST", "/api/leave"):
                page.signed_in.pop((self.headers.get("Authorization") or "").removeprefix("Bearer ").strip(), None)
                return {}
            if (method, path) == ("GET", "/api/proposals"):
                return page.proposals()
            if (method, path) == ("POST", "/api/proposal"):
                if not (one := page.show(str(self._json().get("id") or ""))):
                    raise _No(404, "there is no such proposal, or it is being written to; look again")
                return one
            if (method, path) == ("GET", "/api/plan"):
                return page.plan()
            if (method, path) == ("GET", "/api/memory"):
                return page.memories(ask.get("q", "")[:500])
            if (method, path) == ("GET", "/api/entry"):
                from memory_mcp import index
                return {"text": index.entry(ask.get("ref", ""), 3)}
            if (method, path) == ("POST", "/api/memory"):
                got = self._json()
                if not (done := page.mend(str(got.get("do")), str(got.get("ref") or ""), str(got.get("text") or "").strip())):
                    raise _No(404, "there is no such memory, or nothing to do with it")
                return {"done": done}
            if (method, path) == ("GET", "/api/skills"):
                return skills.laid_out(paths.home(), page.state_dir)
            if (method, path) == ("GET", "/api/skill"):
                if not (one := skills.whole(paths.home(), ask.get("where", ""), ask.get("name", ""))):
                    raise _No(404, "there is no such skill")
                return {**one, "text": visible(one["text"])}
            if (method, path) == ("POST", "/api/skill"):
                got = self._json()
                if not (done := page.skill(str(got.get("do")), str(got.get("name") or ""))):
                    raise _No(404, "there is no such skill, or nothing to do with it")
                return {"done": done}
            if (method, path) == ("GET", "/api/state"):
                return overview.look(page.state_dir, paths.home())
            if (method, path) == ("GET", "/api/exam"):
                return exam.look(page.state_dir)
            if (method, path) == ("POST", "/api/exam"):
                try:
                    exam.begin(page.state_dir, to := str(self._json().get("to") or ""))
                except exam.Cant as e:
                    raise _No(400, str(e)) from None
                return {"done": page._note(f"an exam with {to}, by Operator, on the page", "It has begun.")}
            if (method, path) == ("POST", "/api/set"):
                got = self._json()
                return {"done": page.set(str(got.get("what")), str(got.get("which") or ""), str(got.get("value") or ""))}
            raise _No(404, "there is nothing here")

        def _chat(self, ask: dict) -> dict:
            heard, said = (int(ask[k]) if ask.get(k, "").isdigit() else None for k in ("heard", "said"))
            until, was = time.monotonic() + (WAIT_S if ask.get("wait") else 0), ask.get("busy", "")
            while True:
                try:
                    got = page.conversation(heard, said)
                except sqlite3.Error as e:
                    raise _No(503, f"the record is in use: {e}") from None
                if got["rows"] or got["busy"] != was or time.monotonic() >= until:
                    return got
                time.sleep(0.5)

        # ------------------------------------------------------------ what comes in and goes out
        def _body(self, most: int) -> bytes:
            size = self.headers.get("Content-Length") or ""
            if not size.isdigit():
                raise _No(411, "say how long it is")
            if int(size) > most:
                raise _No(413, f"more than {most} bytes")
            self.taken = True
            return self.rfile.read(int(size))

        def _json(self) -> dict:
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):       # a foreign page can't send this unasked
                raise _No(415, "send it as application/json")
            try:
                got = json.loads(self._body(MAX_WORDS))
            except ValueError:
                raise _No(400, "that is not JSON") from None
            if not isinstance(got, dict):
                raise _No(400, "an object is wanted")
            return got

        def _head(self, status: int, size: int, kind: str, **more) -> None:
            if not self.taken and (self.command == "POST" or self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding")):
                # What it still has to say would be taken for the next request. A little of it is read all the same: a door
                # shut in the middle of a word takes the answer with it
                self.close_connection, rest = True, self.headers.get("Content-Length") or ""
                if rest.isdigit():
                    self.rfile.read(min(int(rest), 2 ** 20))
            self.send_response(status)
            for k, v in {"Content-Type": kind, "Content-Length": str(size), "Cache-Control": "no-store", "Content-Security-Policy": RULES,
                         "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
                         **({"Connection": "close"} if self.close_connection else {}), **more}.items():
                self.send_header(k, v)
            self.end_headers()

        def _give(self, status: int, body: bytes, kind: str) -> None:
            self._head(status, len(body), kind)
            self.wfile.write(body)

        def _give_file(self, p: Path) -> None:
            self._head(200, p.stat().st_size, "application/octet-stream", **{"Content-Disposition": "attachment"})
            with p.open("rb") as fh:
                while piece := fh.read(2 ** 16):
                    self.wfile.write(piece)
    return Door
