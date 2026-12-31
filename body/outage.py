"""When Claude itself can't be reached: no network, a sign-in that ran out, their service failing, or a Claude Code that
won't start, as while it updates itself.

An ordinary error uses up what it hits: after a few tries the message or wake-up is given up. An outage is nobody's
error, so it is treated the way a usage cap is: what was due stays due, nothing new is started, and the body looks
again until the mind answers."""
from __future__ import annotations

import re
import socket
from datetime import datetime, timedelta
from pathlib import Path

CREDENTIALS = Path.home() / ".claude" / ".credentials.json"
HOST = ("api.anthropic.com", 443)

# the CLI's own wordings, as seen in its output and in the body's log
_NETWORK = re.compile(r"can't reach the api|unable to connect to api|connection error|check your internet|fetch failed|socket hang up|"
                      r"socket connection was closed|"
                      r"\b(ENOTFOUND|EAI_AGAIN|ECONNRESET|ECONNREFUSED|ECONNABORTED|ETIMEDOUT|ENETUNREACH|EHOSTUNREACH)\b", re.I)
_SERVICE = re.compile(r"api error: (5\d\d|403)\b|overloaded|cloudflare|internal server error|request timed out", re.I)
_SIGNIN = re.compile(r"failed to authenticate|not logged in|run /login|auth login|api error: 401\b", re.I)

# The CLI gives the later of a login's two end dates; it can end up to three days sooner, and using it does not extend
# it (code.claude.com/docs/en/authentication: "Before the earlier date, sign in again"). Operator hears
# this many days before the earlier date, once each; 0 is the time between the two.
SIGNIN_EARLY = timedelta(days=3)
SIGNIN_NOTICE_DAYS = (5, 1, 0)

PLAIN = {"network": "the network can't reach Claude", "signin": "Claude Code is signed out",
         "service": "Claude's service is failing", "program": "Claude Code can't be started"}
TELL = {"network": "Agent can't reach Claude right now (the network). Your messages are kept and will be answered when it's back.",
        "signin": "Agent is signed out of Claude. At the computer, run: claude auth login. Your messages and Agent's "
                  "wake-ups are kept until then.",
        "service": "Claude's service is failing right now. Your messages are kept and will be answered when it recovers.",
        "program": "Claude Code can't be started right now; it may be updating itself. Your messages are kept and will be "
                   "answered when it starts."}
# minutes before each new try; the last repeats. A try costs a failed turn in the transcript, so they are not made
# every tick: the network is asked first, and a sign-in is noticed when the credentials file changes.
WAITS = {"network": (1, 2, 5, 10), "signin": (15, 30, 60), "service": (1, 2, 5, 10, 20, 30), "program": (1, 2, 5, 10)}


def kind_of(said: str) -> str | None:
    """network, service, signin, or None when the failure is something else. Ask only about the CLI's own error text."""
    for kind, pattern in (("network", _NETWORK), ("service", _SERVICE), ("signin", _SIGNIN)):
        if pattern.search(said or ""):
            return kind
    return None


def reachable() -> bool:
    try:
        socket.create_connection(HOST, timeout=3).close()
        return True
    except OSError:
        return False


def signed_in_at() -> float:
    try:
        return CREDENTIALS.stat().st_mtime
    except OSError:
        return 0.0


def local_time(stamp: str | None) -> datetime | None:
    """The CLI's `credential_expires_at` (ISO, UTC) as this machine's clock shows it."""
    try:
        return datetime.fromisoformat((stamp or "").replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return None


def signin_notice(stamp: str | None, now: datetime) -> tuple[int, str] | None:
    """(which notice, its words) while the sign-in's end is near, else None."""
    last = local_time(stamp)
    if not last or now >= last:
        return None                                    # unknown, or over: then the outage says it
    first = last - SIGNIN_EARLY
    near = [d for d in SIGNIN_NOTICE_DAYS if first - now <= timedelta(days=d)]
    if not near:
        return None
    when = (f"between {first:%A %d %B} and {last:%A %d %B}" if min(near) else f"at any time now, {last:%A %d %B at %H:%M} at the latest")
    return min(near), f"Agent's sign-in to Claude ends {when}"


class Outage:
    def __init__(self, kind: str, now: datetime, before: "Outage | None" = None):
        self.kind = kind
        self.since = before.since if before else now
        self.tries = before.tries + 1 if before else 1
        waits = WAITS[kind]
        self.until = now + timedelta(minutes=waits[min(self.tries, len(waits)) - 1])
        self.credentials = signed_in_at()

    def over(self, now: datetime) -> bool:
        """Is it worth trying the mind again?"""
        if self.kind == "signin" and signed_in_at() != self.credentials:
            return True
        return now >= self.until and (self.kind != "network" or reachable())
