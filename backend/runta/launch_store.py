"""Where launches are kept while they run and after they end, so the page can ask
"how is launch X doing?" as often as it likes (GET /v1/launches/{id}).

A launch is one "Create agent and do a first run". It runs in the background
(see backend/api/launches.py) and is saved after every step.

Two stores with the same methods, like the ledger (ledger.py):
- MemoryLaunchStore: a dict. Locally, and in tests. Forgets everything on restart.
- FirestoreLaunchStore: one Firestore document per launch, so a launch survives
  Cloud Run moving the page's requests to a new server.
"""

import threading
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from backend.planning.sizing import Plan
from backend.runta.flow import LaunchResult, Step

# running: in progress (see `step`). succeeded: `result` is set. failed: `error` is set.
LaunchStatus = Literal["running", "succeeded", "failed"]


class Launch(BaseModel):
    """One launch, as stored and (minus `fingerprint`) as the API returns it."""

    id: str
    status: LaunchStatus
    # The step in progress while running; None once it has ended.
    step: Step | None
    # The plan the server built from the request. What is created is exactly this.
    plan: Plan
    result: LaunchResult | None = None
    # {"code", "message", "retryable"}, as in backend/api/errors.py.
    error: dict | None = None
    agent_id: str | None = None
    # The visitor's GitHub repo ("owner/name") the first run worked on; None for the sample task.
    repo: str | None = None
    # Public demo only: when the clean-up job deletes the agent.
    deletes_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    # A hash of the request, to spot the same Idempotency-Key sent with another plan.
    # Never sent to the browser.
    fingerprint: str = Field(exclude=True)


class LaunchStore(Protocol):
    def create_if_absent(self, launch: Launch) -> Launch:
        """Saves `launch` unless one with its id exists; returns whichever is stored."""
        ...

    def get(self, launch_id: str) -> Launch | None: ...

    def save(self, launch: Launch) -> None:
        """Replaces the stored launch. Only its own background job (and the check for
        interrupted launches) writes to a launch, so there is nothing to merge."""
        ...


class MemoryLaunchStore:
    def __init__(self):
        self._launches: dict[str, Launch] = {}
        self._lock = threading.Lock()

    def create_if_absent(self, launch: Launch) -> Launch:
        with self._lock:
            return self._launches.setdefault(launch.id, launch)

    def get(self, launch_id: str) -> Launch | None:
        with self._lock:
            return self._launches.get(launch_id)

    def save(self, launch: Launch) -> None:
        with self._lock:
            self._launches[launch.id] = launch


class FirestoreLaunchStore:
    """tailor_launches/<launch id>, the Launch as JSON (fingerprint included)."""

    def __init__(self, client):
        # `client` is a google.cloud.firestore.Client (see make_firestore_launch_store).
        self._launches = client.collection("tailor_launches")

    def create_if_absent(self, launch: Launch) -> Launch:
        from google.api_core.exceptions import AlreadyExists

        try:
            # create() fails if the document exists, so two requests with the same
            # Idempotency-Key cannot both start a launch.
            self._launches.document(launch.id).create(_to_document(launch))
            return launch
        except AlreadyExists:
            return self.get(launch.id)

    def get(self, launch_id: str) -> Launch | None:
        snapshot = self._launches.document(launch_id).get()
        return _from_document(snapshot.to_dict()) if snapshot.exists else None

    def save(self, launch: Launch) -> None:
        self._launches.document(launch.id).set(_to_document(launch))


def _to_document(launch: Launch) -> dict:
    # mode="json": datetimes become ISO text, so the document reads back exactly.
    return {**launch.model_dump(mode="json"), "fingerprint": launch.fingerprint}


def _from_document(data: dict) -> Launch:
    return Launch.model_validate(data)


def make_firestore_launch_store() -> FirestoreLaunchStore:
    """Connects with Cloud Run's own service account; no key file is involved."""
    from google.cloud import firestore

    return FirestoreLaunchStore(firestore.Client())
