"""When the mind itself can't be reached: no network, a sign-in that ran out, a service that fails, or a CLI that won't
start, as while it updates itself.

An ordinary error uses up what it hits: after a few tries the message or wake-up is given up. An outage is nobody's
error, so it is treated the way a usage cap is: what was due stays due, nothing new is started, and the body looks
again until the mind answers. How each CLI words these is its engine's to know (Engine.kind_of)."""
from __future__ import annotations

import socket
from datetime import datetime, timedelta

from .engines import active

# Claude Code gives the later of a login's two end dates (no other engine here gives any); it can end up to three days sooner, and using it does not extend
# it (code.claude.com/docs/en/authentication: "Before the earlier date, sign in again"). Operator hears
# this many days before the earlier date, once each; 0 is the time between the two.
SIGNIN_EARLY = timedelta(days=3)
SIGNIN_NOTICE_DAYS = (5, 1, 0)



def plain(kind: str) -> str:
    """For the daily log."""
    e = active()
    return {"network": f"the network can't reach {e.mind}", "signin": f"{e.cli} is signed out",
            "service": f"{e.mind}'s service is failing", "program": f"{e.cli} can't be started"}[kind]


def tell(kind: str) -> str:
    """For Operator, once an outage."""
    e = active()
    return {"network": f"Agent can't reach {e.mind} right now (the network). Your messages are kept and will be answered when it's back.",
            "signin": f"Agent is signed out of {e.mind}. At the computer, run: {e.SIGN_IN}. Your messages and Agent's "
                      "wake-ups are kept until then.",
            "service": f"{e.mind}'s service is failing right now. Your messages are kept and will be answered when it recovers.",
            "program": f"{e.cli[0].upper()}{e.cli[1:]} can't be started right now; it may be updating itself. Your messages are kept and "
                       "will be answered when it starts."}[kind]


# minutes before each new try; the last repeats. A try costs a failed turn in the transcript, so they are not made
# every tick: the network is asked first, and a sign-in is noticed when the credentials file changes.
WAITS = {"network": (1, 2, 5, 10), "signin": (15, 30, 60), "service": (1, 2, 5, 10, 20, 30), "program": (1, 2, 5, 10)}


def reachable() -> bool:
    host = active().HOST
    if not host:
        return True              # nothing to ask: the next breath will tell
    try:
        socket.create_connection(host, timeout=3).close()
        return True
    except OSError:
        return False


def signed_in_at() -> float:
    try:
        return active().CREDENTIALS.stat().st_mtime
    except (AttributeError, OSError):
        return 0.0


def local_time(stamp: str | None) -> datetime | None:
    """When a sign-in ends (ISO, UTC) as this machine's clock shows it."""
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
    return min(near), f"Agent's sign-in to {active().mind} ends {when}"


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
