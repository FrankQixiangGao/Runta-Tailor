"""Extra protection for the PUBLIC deploy (Cloud Run + Vercel, PUBLIC_DEPLOY=1).

Locally the server only listens on 127.0.0.1, so only the person at the keyboard
can use it. On the internet anyone can, and "Create agent" spends real money in
Frank's Runta account. So the public deploy adds, on top of security.py:

1. An access code, asked for only by "Create agent". The chat and the plan stay open.
2. Caps: a few launches per day and a few in total (ledger.py keeps the count).
3. Every created agent is deleted `delete_after` later. Runta does it itself: the
   agent is set to shut down SHUTDOWN_BEFORE_DELETE before that time and to be
   deleted that long after shutting down (Runta's auto shutdown and auto delete,
   tried by hand on 2026-12-07). The clean-up job is a second line, for an agent
   whose policies could not be set.
4. A kill switch: LAUNCH_ENABLED=0 refuses every launch.
5. A limit on chat messages per visitor per minute, and on all chat messages per
   day, because each one is a paid call to Claude. The same kind of limit on tries
   at the access code.

Every value here comes from server.py, which reads them from the environment.
"""

import hmac
import math
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import timedelta

from backend.runta.ledger import Caps, Ledger


@dataclass(frozen=True)
class Refusal:
    """Why a request was refused, and how many seconds until trying again can work."""

    message: str
    retry_after: int


@dataclass
class RateLimit:
    """At most `per_minute` requests per visitor per minute, and `per_day` in total.

    Kept in memory: it starts again from zero when Cloud Run restarts the server.
    That is fine because it only slows abuse down. The hard limit on spending is
    the monthly cap set in the Anthropic Console.
    """

    per_minute: int
    per_day: int
    _recent: dict[str, deque] = field(default_factory=lambda: defaultdict(deque))
    _day: int = -1
    _day_count: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def refusal(self, visitor: str, now: float | None = None) -> Refusal | None:
        """Counts this request. Returns None if it may go ahead; otherwise why not."""
        now = time.time() if now is None else now
        with self._lock:
            today = int(now // 86400)  # the UTC day number
            if today != self._day:
                self._day, self._day_count = today, 0
                self._recent.clear()  # also keeps the dict from growing forever
            if self._day_count >= self.per_day:
                until_midnight_utc = 86400 - now % 86400
                return Refusal("The demo has reached today's limit. Please try again tomorrow.", math.ceil(until_midnight_utc))

            recent = self._recent[visitor]
            while recent and now - recent[0] >= 60:
                recent.popleft()
            if len(recent) >= self.per_minute:
                until_oldest_expires = 60 - (now - recent[0])
                return Refusal("Too many requests. Please wait a minute and try again.", math.ceil(until_oldest_expires))

            recent.append(now)
            self._day_count += 1
            return None


# The demo agent shuts down this long before it is deleted (see point 3 above).
SHUTDOWN_BEFORE_DELETE = timedelta(minutes=5)


@dataclass(frozen=True)
class PublicDemo:
    # The only web address whose page may call this API (the Vercel site).
    allowed_origin: str
    access_code: str
    # Sent by the clean-up job (Cloud Scheduler) as "Authorization: Bearer <token>".
    cleanup_token: str
    launch_enabled: bool
    caps: Caps
    delete_after: timedelta
    ledger: Ledger
    chat_limit: RateLimit
    # Tries at "Create agent" (right or wrong code), so the code cannot be guessed by brute force.
    code_attempts: RateLimit

    @property
    def shutdown_after(self) -> timedelta:
        return self.delete_after - SHUTDOWN_BEFORE_DELETE

    def runta_policies(self) -> dict:
        """The runtime policies that make Runta delete the agent `delete_after` after it
        is set up. Runta's auto delete counts from shutdown, so it takes both."""
        return {
            "auto_shutdown_policy": {"mode": "enabled", "after_seconds": int(self.shutdown_after.total_seconds())},
            "auto_delete_policy": {"mode": "enabled", "after_seconds": int(SHUTDOWN_BEFORE_DELETE.total_seconds())},
        }


def secret_matches(given: str | None, expected: str) -> bool:
    """True when `given` equals `expected` (the access code, or the clean-up token).

    compare_digest takes the same time whether the first or the last letter is
    wrong, so a secret cannot be guessed one letter at a time by timing answers."""
    return given is not None and hmac.compare_digest(given.encode(), expected.encode())


def visitor_id(forwarded_for: str | None, peer: str | None) -> str:
    """The visitor's IP address.

    Behind Cloud Run, the connection comes from Google's front end, and the real
    address is in X-Forwarded-For. A visitor can put anything at the start of that
    header, but Google's front end appends the address it actually saw, so the
    LAST entry is the one we can trust.
    """
    if forwarded_for:
        return forwarded_for.split(",")[-1].strip()
    return peer or "unknown"
