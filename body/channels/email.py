"""E-mail: an address of the agent's own, read over IMAP and written over SMTP. Slow, and everywhere.

Anyone can write any name into "From". So a mail counts as Operator's only when the agent's own provider says, in the line it
puts on top of every mail, that the sender's domain vouches for it (DMARC). Even then it can't let a change into the runtime:
whoever gets into the mailbox could write it."""
from __future__ import annotations

import html
import imaplib
import re
import smtplib
import ssl
import time
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from .base import Channel, Heard, Refused, Trouble

LOOK_S = 30
MAX_MAIL = 35 * 2 ** 20
FORWARDS = re.compile(r"^(-{3,} ?Forwarded message.*|Begin forwarded message:\s*)$", re.M | re.I)
OTHERS = re.compile(r"^(-{3,} ?(Original Message|Forwarded message).*|Begin forwarded message:\s*|_{10,}\s*|From: .+@.*)$", re.M | re.I)      # from here on all is somebody else's
WROTE = re.compile(r"^(On|Am) [^\n]{5,200}(\n[^\n]{0,100})? ?(wrote|schrieb[^\n]{0,100}):\s*$", re.M)
ANSWER = re.compile(r"(?i)(re|aw|sv|antw)\s*:")


class Email(Channel):
    name, label = "email", "E-mail"
    keys, settings = ("EMAIL_PASSWORD",), ("EMAIL_ADDRESS", "EMAIL_IMAP", "EMAIL_SMTP", "EMAIL_OPERATOR", "EMAIL_TRUSTS")
    limit = 200_000
    file_limit = 18 * 2 ** 20          # a mail may have 25 MB as a rule, and a file grows by a third in it
    approves = False
    how = ("The agent needs a mailbox of its own, never yours. With Gmail: switch 2-Step Verification on and make an app password for it\n"
           "(https://myaccount.google.com/apppasswords); imap.gmail.com and smtp.gmail.com.")
    asks = {"EMAIL_ADDRESS": "The agent's address", "EMAIL_IMAP": "Its IMAP server (imap.…)", "EMAIL_SMTP": "Its SMTP server (smtp.…)",
            "EMAIL_OPERATOR": "Your own address, from which you will write to it"}

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.box: imaplib.IMAP4_SSL | None = None
        self.last: tuple[str, str] = ("", "")          # the mail that the next answer belongs under: (its id, its subject)

    def check(self) -> str:
        self._open()
        with self._post():
            pass
        return self.have["EMAIL_ADDRESS"]

    def learn(self, raw) -> dict[str, str]:
        """Who the provider signs its findings as, which no one could be asked for."""
        by, _ = _findings(raw[1])
        if not by or not self._vouched(raw[1], by):
            raise Trouble("the agent's mail provider doesn't say of this mail that your domain vouches for it (dmarc=pass), so anyone could write to the "
                          "agent as you; use another provider for it, or write from another address of yours")
        return {"EMAIL_TRUSTS": by}

    # ---------------------------------------------------------------- inbound
    def _open(self) -> imaplib.IMAP4_SSL:
        if self.box is None:
            host, _, port = self.have["EMAIL_IMAP"].partition(":")
            try:
                box = imaplib.IMAP4_SSL(host, int(port or 993), ssl_context=ssl.create_default_context(), timeout=60)
                box.login(self.have["EMAIL_ADDRESS"], self.have["EMAIL_PASSWORD"])
            except imaplib.IMAP4.error as e:
                raise Trouble(f"IMAP: {e}") from None
            self.box = box
        return self.box

    def _do(self, *command) -> list:
        kind, data = self._open().uid(*command)
        if kind != "OK":
            raise Trouble(f"IMAP: {command[0]} said {kind}")
        return data

    def _hear(self, mark):
        try:
            if mark:
                time.sleep(LOOK_S)
            box = self._open()
            kind, _ = box.select("INBOX", readonly=True)
            if kind != "OK":
                raise Trouble("IMAP: there is no INBOX")
            age = box.response("UIDVALIDITY")[1][0].decode()
            here = [int(n) for n in (self._do("SEARCH", "ALL")[0] or b"").split()]
            was, _, seen = (mark or "").partition(":")
            if was != age:                               # the first look, or the mailbox was built anew: what is there now is not news
                return [(f"{age}:{max(here, default=0)}", None)]
            return [x for n in here if n > int(seen) for x in [(f"{age}:{n}", self._fetch(n))]]
        except BaseException:
            box, self.box = self.box, None               # a connection in an unknown state is no use
            try:
                box and box.shutdown()
            except OSError:
                pass
            raise

    def _fetch(self, n: int):
        """The whole mail only when its head says that it is Operator's."""
        head = _bytes(self._do("FETCH", str(n), "(BODY.PEEK[HEADER])"))
        if head is None or not self.from_operator((n, head)):
            return n, head or b"", None
        size = re.search(rb"RFC822\.SIZE (\d+)", b" ".join(x for x in self._do("FETCH", str(n), "(RFC822.SIZE)") if isinstance(x, bytes)))
        whole = _bytes(self._do("FETCH", str(n), "(BODY.PEEK[])")) if size and int(size.group(1)) <= MAX_MAIL else None
        return n, head, whole

    def from_operator(self, raw) -> bool:
        """One sender, the right one, and the provider's word that it is no other."""
        m = message_from_bytes(raw[1], policy=policy.compat32)
        me = self.have["EMAIL_OPERATOR"].lower()
        if [_address(str(v)) for v in m.get_all("From") or []] != [me] or str(m.get("Auto-Submitted") or "no").strip().lower() != "no":
            return False
        trusts = self.have.get("EMAIL_TRUSTS", "").lower()
        return not trusts or self._vouched(raw[1], trusts)          # none yet: the setup, which is about to learn it

    def _vouched(self, head: bytes, trusts: str) -> bool:
        by, found = _findings(head)
        at = self.have["EMAIL_OPERATOR"].lower().rpartition("@")[2]
        return by == trusts and found.get("dmarc") == "pass" and f".{at}".endswith("." + found.get("header.from", at))

    def read(self, raw) -> Heard | None:
        n, head, whole = raw
        if not self.from_operator(raw):
            self.stranger(str(message_from_bytes(head, policy=policy.default).get("From") or "nobody"))
            return None
        m = message_from_bytes(whole or head, policy=policy.default)
        subject = " ".join(str(m.get("Subject") or "").split())
        ref = str(m.get("Message-ID") or f"{n}").strip()
        self.last = (ref, subject)
        if whole is None:
            return Heard(ref=ref, text=f"(a mail, “{subject}”, that is too large to fetch)", proven=False)
        text, about, passed_on = _words(m)
        if subject and not ANSWER.match(subject) and not (passed_on and re.match(r"(?i)(fwd?|wg)\s*:", subject)):
            text = f"{subject}\n\n{text}".strip()
        media = []
        for part in m.iter_attachments():
            data = part.get_payload(decode=True)
            if data:
                media.append(self.take_file("file", lambda d=data: iter([d]), part.get_filename(), spoken=part.get_content_maintype() == "audio"))
        if not (text or passed_on or media):             # it is theirs, so it is never passed over in silence
            text = f"(a mail, “{subject}”, in which nothing but a quotation of an earlier one could be found)"
        return Heard(ref=ref, text=text, media=media, about=about, passed_on=passed_on, proven=False)

    # ---------------------------------------------------------------- outbound
    def _post(self) -> smtplib.SMTP:
        host, _, port = self.have["EMAIL_SMTP"].partition(":")
        sure = ssl.create_default_context()
        if port in ("", "465"):
            s = smtplib.SMTP_SSL(host, 465, timeout=60, context=sure)
        else:
            s = smtplib.SMTP(host, int(port), timeout=60)
            s.starttls(context=sure)
        try:
            s.login(self.have["EMAIL_ADDRESS"], self.have["EMAIL_PASSWORD"])
        except smtplib.SMTPAuthenticationError as e:
            s.close()
            raise Trouble(f"SMTP: the sign-in was refused ({e.smtp_code})") from None
        return s

    def _say(self, piece: str, mark: str, answers: tuple[str, ...]) -> int | None:
        self._mail(piece)
        return None

    def _mail(self, text: str, file: Path | None = None) -> None:
        under, subject = self.last
        m = EmailMessage(policy=policy.SMTP)
        m["From"], m["To"] = self.have["EMAIL_ADDRESS"], self.have["EMAIL_OPERATOR"]
        m["Subject"] = (subject if subject.lower().startswith("re:") else f"Re: {subject}") if subject else " ".join(text.split())[:70] or "From your agent"
        m["Message-ID"], m["Auto-Submitted"] = make_msgid(domain=self.have["EMAIL_ADDRESS"].rpartition("@")[2]), "auto-generated"
        if under.startswith("<"):
            m["In-Reply-To"] = m["References"] = under
        m.set_content(text or "(a file)")
        if file:
            m.add_attachment(file.read_bytes(), maintype="application", subtype="octet-stream", filename=file.name)
        try:
            with self._post() as s:
                s.send_message(m)
        except smtplib.SMTPRecipientsRefused as e:
            raise Refused(f"SMTP: {e}") from None
        except smtplib.SMTPDataError as e:
            raise (Refused if e.smtp_code >= 500 else Trouble)(f"SMTP: {e}") from None

    def _put(self, path: Path, caption: str, kind: str) -> None:
        self._mail(caption, path)


def _bytes(data: list) -> bytes | None:
    return next((x[1] for x in data if isinstance(x, tuple)), None)


def _address(line: str) -> str:
    """The one address in a From line, or "" when there could be doubt which it is. Programs disagree about odd ones, and the provider
    may have vouched for another than the one read here."""
    line = re.sub(r'"(\\.|[^"\\])*"', "", " ".join(line.split()))
    m = re.fullmatch(r"(?:[^<>@,:;()\\]*<\s*([^\s<>@,:;()\\]+@[\w.-]+)\s*>|([^\s<>@,:;()\\]+@[\w.-]+))\s*", line)
    return (m.group(1) or m.group(2)).lower() if m else ""


def _findings(head: bytes) -> tuple[str, dict[str, str]]:
    """What the provider found out about the sender: (who says so, {"dmarc": "pass", …}). Only the line on top is the provider's own; a
    sender can put more of the kind below it."""
    m = message_from_bytes(head, policy=policy.compat32)
    lines = m.get_all("Authentication-Results") or []
    if not lines:
        return "", {}
    line, was = re.sub(r'"(\\.|[^"\\])*"', '""', " ".join(str(lines[0]).split())), None      # the sender's own words can stand in quotes and in brackets
    while line != was:
        line, was = re.sub(r"\([^()]*\)", " ", line), line
    by, _, rest = line.partition(";")
    found: dict[str, str] = {}
    for k, v in re.findall(r"(?:^|;)\s*(\w+)\s*=\s*(\w+)", rest.lower()) + re.findall(r"\b(header\.from)\s*=\s*([\w.-]+)", rest.lower()):
        found[k] = v if found.get(k, v) == v else "mixed"
    return by.split(" ")[0].strip().lower(), found


def _words(m) -> tuple[str, str, list[tuple[str, str]]]:
    """(what is newly written in it, what it answers, what it passes on: whose, and what)."""
    part = m.get_body(preferencelist=("plain", "html"))
    if part is None:
        return "", "", []
    text = part.get_content()
    if part.get_content_subtype() == "html":
        text = re.sub(r"(?is)<(style|script|head)\b.*?</\1>", "", text)
        text = re.sub(r"(?i)<blockquote\b[^>]*>", "\n\x01\n", re.sub(r"(?i)</blockquote>", "\n\x02\n", text))
        text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", text)))
        text = _marked(text)
    text = text.replace("\r\n", "\n")
    text, cut, rest = (text[:c.start()], c, text[c.start():]) if (c := OTHERS.search(text)) else (text, None, "")
    for w in reversed(list(WROTE.finditer(text))):       # "… wrote:" belongs to the quotation under it, or to all that follows when nothing there is marked
        after = text[w.end():].lstrip()
        if after.startswith(">") or not after:
            text = text[:w.start()] + text[w.end():]
        else:
            text, cut, rest = text[:w.start()], w, text[w.end():] + rest
    new = "\n".join(ln for ln in text.split("\n") if not ln.startswith(">"))
    old = "\n".join(ln.lstrip("> ") for ln in text.split("\n") if ln.startswith(">")).strip()
    new = re.sub(r"\n{3,}", "\n\n", re.split(r"(?m)^-- $", new)[0]).strip()
    if cut and (FORWARDS.match(cut.group()) or not new):          # a mail passed on, or an answer in which the two can't be told apart
        sender = re.search(r"(?m)^\W*(?:From|Von):\W*(.+)$", rest)
        return new, old, [(sender.group(1).strip("* ") if sender else "the mail it answers", rest[len(cut.group()) if rest.startswith(cut.group()) else 0:].strip())]
    return new, old or rest.strip(), []


def _marked(text: str) -> str:
    """The quotations of a web page's kind marked as those of a plain mail are."""
    deep, out = 0, []
    for ln in text.split("\n"):
        if ln.strip() in ("\x01", "\x02"):
            deep = max(0, deep + (1 if ln.strip() == "\x01" else -1))
        else:
            out.append("> " * deep + ln)
    return "\n".join(out)
