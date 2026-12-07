"""The launch ledger: how many agents the public demo has created, and which
ones must be deleted.

Only the public deploy needs it (see server.py, PUBLIC_DEPLOY=1). The public page
creates REAL agents in Frank's Runta account, so it keeps a written record:

- Caps: at most `per_day` launches per UTC day and `total` launches ever. A launch
  is counted when it STARTS, even if it later fails, because a failed launch may
  still have created an agent. Counting attempts is the safe side.
- Clean-up: every agent the demo creates is written down with its creation time,
  and deleted `delete_after` later by the clean-up job (routes.py, /v1/cleanup).

Two kinds of ledger with the same methods:
- MemoryLedger: a Python dict. For tests and for running the public mode locally.
  It forgets everything when the process stops.
- FirestoreLedger: the same records in Google Firestore, so they survive Cloud Run
  starting and stopping the server (it stops it whenever nobody is using it).
"""

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol


@dataclass(frozen=True)
class Caps:
    per_day: int
    total: int


class Ledger(Protocol):
    def try_reserve(self, now: datetime, caps: Caps) -> bool:
        """Counts one launch if the caps allow it. False (and nothing counted) if not."""
        ...

    def launches_left(self, now: datetime, caps: Caps) -> int:
        """How many more launches the caps allow right now."""
        ...

    def record_agent(self, agent_id: str, created_at: datetime) -> None:
        """Writes down an agent the demo created, so the clean-up job deletes it."""
        ...

    def agents_due(self, now: datetime, delete_after: timedelta) -> list[str]:
        """Agents created at least `delete_after` ago and not deleted yet."""
        ...

    def mark_deleted(self, agent_id: str) -> None: ...


def _day(now: datetime) -> str:
    """The UTC day, such as "2026-12-07". The daily cap resets at midnight UTC."""
    return now.date().isoformat()


def _count_today(saved_day: str, saved_count: int, now: datetime) -> int:
    """The saved daily count, or 0 if it was saved on an earlier UTC day."""
    return saved_count if saved_day == _day(now) else 0


def _launches_left(caps: Caps, day_count: int, total: int) -> int:
    """Launches still allowed: the smaller of what is left today and what is left
    in total, never below 0."""
    return max(0, min(caps.per_day - day_count, caps.total - total))


@dataclass
class MemoryLedger:
    total: int = 0
    day: str = ""
    day_count: int = 0
    # Every agent the demo created, by id, and which of them are deleted.
    created_at: dict[str, datetime] = field(default_factory=dict)
    deleted: set[str] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def try_reserve(self, now: datetime, caps: Caps) -> bool:
        with self._lock:
            day_count = _count_today(self.day, self.day_count, now)
            if _launches_left(caps, day_count, self.total) == 0:
                return False
            self.day, self.day_count, self.total = _day(now), day_count + 1, self.total + 1
            return True

    def launches_left(self, now: datetime, caps: Caps) -> int:
        with self._lock:
            return _launches_left(caps, _count_today(self.day, self.day_count, now), self.total)

    def record_agent(self, agent_id: str, created_at: datetime) -> None:
        with self._lock:
            self.created_at[agent_id] = created_at

    def agents_due(self, now: datetime, delete_after: timedelta) -> list[str]:
        with self._lock:
            return [
                agent_id
                for agent_id, created_at in self.created_at.items()
                if agent_id not in self.deleted and now - created_at >= delete_after
            ]

    def mark_deleted(self, agent_id: str) -> None:
        with self._lock:
            self.deleted.add(agent_id)


class FirestoreLedger:
    """The ledger in Firestore. Two collections:

    tailor_counters/launches   {total, day, day_count}       one document
    tailor_agents/<agent id>   {created_at, deleted}         one per agent

    The counter is changed inside a transaction, so two launches at the same moment
    cannot both take the last slot. There are at most `total` agent documents (10),
    so the clean-up reads them all and filters here, which needs no Firestore index.
    """

    def __init__(self, client):
        # `client` is a google.cloud.firestore.Client (see make_firestore_ledger).
        self._client = client
        self._counter = client.collection("tailor_counters").document("launches")
        self._agents = client.collection("tailor_agents")

    def _counts(self, snapshot, now: datetime) -> tuple[int, int]:
        data = (snapshot.to_dict() or {}) if snapshot.exists else {}
        return _count_today(data.get("day", ""), data.get("day_count", 0), now), data.get("total", 0)

    def try_reserve(self, now: datetime, caps: Caps) -> bool:
        from google.cloud import firestore

        @firestore.transactional
        def reserve(transaction) -> bool:
            day_count, total = self._counts(self._counter.get(transaction=transaction), now)
            if _launches_left(caps, day_count, total) == 0:
                return False
            transaction.set(self._counter, {"total": total + 1, "day": _day(now), "day_count": day_count + 1})
            return True

        return reserve(self._client.transaction())

    def launches_left(self, now: datetime, caps: Caps) -> int:
        day_count, total = self._counts(self._counter.get(), now)
        return _launches_left(caps, day_count, total)

    def record_agent(self, agent_id: str, created_at: datetime) -> None:
        self._agents.document(agent_id).set({"created_at": created_at, "deleted": False})

    def agents_due(self, now: datetime, delete_after: timedelta) -> list[str]:
        due = []
        for snapshot in self._agents.stream():
            data = snapshot.to_dict()
            if not data.get("deleted") and now - data["created_at"] >= delete_after:
                due.append(snapshot.id)
        return due

    def mark_deleted(self, agent_id: str) -> None:
        self._agents.document(agent_id).update({"deleted": True})


def make_firestore_ledger() -> FirestoreLedger:
    """Connects with Cloud Run's own service account; no key file is involved."""
    from google.cloud import firestore

    return FirestoreLedger(firestore.Client())
