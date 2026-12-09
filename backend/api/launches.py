"""Launches: "Create agent and do a first run", as a background job the page polls.

    POST /v1/launches        -> 202 {"id": ..., "status": "running", "step": ...}
    GET  /v1/launches/{id}   -> the same object, until status is "succeeded" or "failed"

Why a background job: a launch takes one to six minutes. Holding one HTTP request
open that long breaks when the visitor's network blinks or the tab is closed, and
the page could not tell whether an agent was made. Now the page gets an id at once,
asks for progress every few seconds, and can pick the launch up again after a reload.

Why an Idempotency-Key: every POST names its launch with a key the page makes up
once per click. Sending the same key again (a retry after a timeout, a double
click) returns the launch that already exists, so it can never create two agents.
The launch id is derived from the key, which makes "same key -> same launch" one
atomic "create if absent" in the store.
"""

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from backend.api.errors import ApiError
from backend.planning.sizing import TaskFields, build_plan
from backend.runta import flow
from backend.runta.client import RuntaApiError
from backend.runta.launch_store import Launch, LaunchStore
from backend.runta.repos import GITHUB_HOSTS, Repo, run_prompt_for

log = logging.getLogger("backend")

# A running launch saves itself at least every few minutes (each wait in the flow
# gives up after 3). Silent for longer means its server stopped without saying so:
# it is reported as interrupted.
INTERRUPTED_AFTER = timedelta(minutes=8)

INTERRUPTED = ApiError(
    500,
    "launch_interrupted",
    "The server stopped in the middle of this setup. If a runtime was created, it is listed "
    "in the Runta dashboard (the public demo deletes its runtimes by itself).",
)


@dataclass
class Launcher:
    store: LaunchStore
    create_runta: Callable[[], flow.RuntaApi]
    timing: flow.Timing
    now: Callable[[], datetime]
    # Runs a job without waiting for it: a thread on a server, the job itself in tests.
    run_in_background: Callable[[Callable[[], None]], None]
    # Told the agent id the moment Runta confirms it (the public demo's ledger).
    # Returns when the agent will be deleted, or None.
    on_agent_created: Callable[[str, datetime], datetime | None] = lambda agent_id, created_at: None
    # Extra runtime policies for every agent (the public demo's auto shutdown and delete).
    policy_overrides: dict | None = None
    # The launches running in this process, by id, as last saved. Read at shutdown.
    _running: dict[str, Launch] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def start(
        self,
        fields: TaskFields,
        idempotency_key: str,
        before_new_launch: Callable[[], None],
        repo: Repo | None = None,
        check_repo: Callable[[Repo], Repo] = lambda repo: repo,
    ) -> Launch:
        """Starts a launch, or returns the one this key already started.

        `repo` is the visitor's GitHub repo for the first run (as typed and parsed),
        or None for the sample task. `check_repo` (GitHub's check) and
        `before_new_launch` (the public demo's caps) run only when a new launch is
        about to start, never for a repeated key: a retry gets its launch back even
        if GitHub is slow to answer by then.
        """
        # The server builds the plan from the fields itself, so the browser cannot
        # choose sizes or policies directly.
        plan = build_plan(fields)
        fingerprint = _fingerprint(fields, repo)
        launch_id = _launch_id(idempotency_key)

        existing = self.store.get(launch_id)
        if existing is None:
            checked_repo = check_repo(repo) if repo else None
            before_new_launch()
            now = self.now()
            new = Launch(
                id=launch_id,
                status="running",
                step=None,
                plan=plan,
                repo=checked_repo.full_name if checked_repo else None,
                created_at=now,
                updated_at=now,
                fingerprint=fingerprint,
            )
            existing = self.store.create_if_absent(new)
            if existing is new:
                self.run_in_background(lambda: self._run(new))

        if existing.fingerprint != fingerprint:
            raise ApiError(
                422,
                "idempotency_key_reused",
                "This Idempotency-Key was already used for a different plan. Use a new key for a new launch.",
            )
        return existing

    def get(self, launch_id: str) -> Launch:
        launch = self.store.get(launch_id)
        if launch is None:
            raise ApiError(404, "not_found", "No launch with this id.")
        if launch.status == "running" and self.now() - launch.updated_at > INTERRUPTED_AFTER:
            launch = self._ended(launch, error=INTERRUPTED)
        return launch

    def shutdown(self, grace_seconds: float) -> None:
        """Called when the server is stopping (a redeploy, the kill switch, Cloud Run
        scaling down). Lets running launches finish for a few seconds, then saves the
        rest as interrupted, so the page says so at once instead of after 8 minutes."""
        deadline = time.monotonic() + grace_seconds
        while self._running and time.monotonic() < deadline:
            time.sleep(0.2)
        with self._lock:
            unfinished = list(self._running.values())
        for launch in unfinished:
            log.error("A launch was interrupted by the server stopping.")
            self._save_end(launch, error=INTERRUPTED)

    # ----- The background job -----

    def _run(self, launch: Launch) -> None:
        """Runs the flow, saving the launch after every step. Never raises: every
        outcome, a crash included, ends as "succeeded" or "failed"."""
        self._track(launch)

        def on_step(step: flow.Step) -> None:
            # Progress is nice to have: failing to save it must not fail the launch.
            nonlocal launch
            launch = launch.model_copy(update={"step": step, "updated_at": self.now()})
            self._track(launch)
            try:
                self.store.save(launch)
            except Exception as error:
                log.warning("Could not save a launch's progress: %s", type(error).__name__)

        def on_created(agent_id: str) -> None:
            # Not best-effort: if the agent cannot be written down, the flow deletes it.
            nonlocal launch
            deletes_at = self.on_agent_created(agent_id, self.now())
            launch = self._saved(launch, agent_id=agent_id, deletes_at=deletes_at)
            self._track(launch)

        try:
            if launch.repo:
                # A visitor's repo: their task, and the network locked to GitHub and the model.
                prompt, allowed_hosts = run_prompt_for(Repo(*launch.repo.split("/", 1))), GITHUB_HOSTS
            else:
                prompt, allowed_hosts = flow.SAMPLE_RUN_PROMPT, None
            result = flow.launch(
                self.create_runta(),
                launch.plan,
                self.timing,
                on_created,
                on_step,
                self.policy_overrides,
                prompt,
                allowed_hosts,
            )
        except Exception as error:
            self._save_end(launch, error=_launch_error(error))
        else:
            self._save_end(launch, result=result)

    def _track(self, launch: Launch) -> None:
        with self._lock:
            self._running[launch.id] = launch

    def _save_end(self, launch: Launch, **outcome) -> None:
        """Saves how the launch ended, trying a few times: the end is what the page waits for."""
        with self._lock:
            if self._running.pop(launch.id, None) is None:
                return  # already saved as interrupted by shutdown()
        for attempt in range(3):
            try:
                self._ended(launch, **outcome)
                return
            except Exception as error:
                log.error("Could not save the end of a launch (try %d): %s", attempt + 1, type(error).__name__)
                time.sleep(2**attempt)

    def _saved(self, launch: Launch, **changes) -> Launch:
        updated = launch.model_copy(update={**changes, "updated_at": self.now()})
        self.store.save(updated)
        return updated

    def _ended(self, launch: Launch, result: flow.LaunchResult | None = None, error: ApiError | None = None) -> Launch:
        return self._saved(
            launch,
            status="succeeded" if result is not None else "failed",
            step=None,
            result=result,
            error=error.body() if error else None,
        )


def _launch_id(idempotency_key: str) -> str:
    """The same key always gives the same id, and the id does not reveal the key."""
    return hashlib.sha256(idempotency_key.encode()).hexdigest()[:32]


def _fingerprint(fields: TaskFields, repo: Repo | None) -> str:
    request = {"fields": fields.model_dump(mode="json"), "repo": repo.key if repo else None}
    return hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()


def _launch_error(error: Exception) -> ApiError:
    """What the page is told when a launch fails. Safe to show: no raw Runta text."""
    if isinstance(error, flow.NoModelProviderError):
        return ApiError(409, "no_model_provider", "No model provider is configured in Runta.")
    if isinstance(error, flow.AgentMaybeCreatedError):
        log.error("Create-agent request was not confirmed; an agent may exist without policies.")
        return ApiError(
            502,
            "runta_unavailable",
            "Runta did not confirm that the runtime was created (no answer, or a server error). "
            "A runtime may exist anyway, WITHOUT auto-suspend. Please check the Runta dashboard "
            "and delete it if it is there.",
        )
    if isinstance(error, flow.LaunchError):
        log.error("Launch failed after the agent was created: %s", error)
        if error.delete_accepted:
            agent_note = "Runta accepted our request to delete the runtime that was created, so it should not keep costing money."
        else:
            agent_note = (
                f"The runtime that was created could NOT be deleted (id {error.agent_id}). "
                "It may still cost money: please delete it in the Runta dashboard."
            )
        return ApiError(502, "runta_unavailable", f"Setup did not finish: {error} {agent_note}", retryable=True)
    if isinstance(error, RuntaApiError):
        # Listing providers failed, or Runta clearly refused the create request (a 4xx).
        return ApiError(502, "runta_unavailable", f"Setup could not start: {error.safe_summary()}. No runtime was created.", retryable=True)
    if isinstance(error, httpx.HTTPError):
        return ApiError(502, "runta_unavailable", "Setup could not start: Runta could not be reached. No runtime was created.", retryable=True)
    # A bug. Logged by type only: the message could contain what the user typed.
    log.error("Unexpected error in a launch: %s", type(error).__name__)
    return ApiError(500, "internal_error", "Something went wrong on the server during setup.")
