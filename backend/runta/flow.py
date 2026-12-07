"""The launch flow: create an agent, apply the budget policies, do one run, read
the token savings. Uses only calls that were
first tried by hand against the real API on 2026-12-05 ("the API test" below).

`launch` takes any object with the RuntaClient methods, so the same code runs
against the real client (live mode) and the in-memory fake (mock mode and tests).
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel

from backend.planning.sizing import Plan
from backend.runta.client import RuntaApiError


class RuntaApi(Protocol):
    """The methods the flow needs. RuntaClient and MockRunta both have them."""

    def list_model_providers(self) -> list[dict]: ...
    def create_agent(self, name: str, model_provider_id: str) -> dict: ...
    def get_runtime(self, runtime_id: str) -> dict: ...
    def patch_runtime_policy(self, runtime_id: str, expected_revision: int, patch: dict) -> dict: ...
    def create_run(self, agent_id: str, prompt: str) -> dict: ...
    def get_run(self, agent_id: str, run_id: str) -> dict: ...
    def get_token_savings(self, runtime_id: str) -> dict: ...
    def delete_agent(self, agent_id: str) -> None: ...


# The first run uses this fixed sample task, not the user's own text, unless the
# visitor gave a public GitHub repo (then repos.py's fixed task on that repo).
# Why: it is short, safe, costs little, and prints a JSON list, which is the kind
# of output Runta's token saving works on. It is the same prompt the API test used.
# The user's description is never sent to the agent. (A visitor's repo is: see
# repos.py for what that does and does not guard against.)
SAMPLE_RUN_PROMPT = """Run this exact shell command once:

python3 -c 'import json; print(json.dumps([{"id": i, "name": "item", "status": "ok", "path": "/var/log/app/service.log"} for i in range(200)]))'

Then reply with only the number of objects in the printed JSON array. Do nothing else."""

AGENT_NAME = "runta-tailor"

# The steps of a launch, in order, as `on_step` reports them (and the page shows them).
Step = Literal["creating_agent", "starting_runtime", "applying_policy", "first_run", "reading_savings"]


@dataclass(frozen=True)
class Timing:
    poll_interval_seconds: float  # wait between status checks
    timeout_seconds: float  # give up waiting for the runtime to start, or the run to end
    savings_attempts: int  # savings appear a few seconds after the run, so look a few times


# Two waits (runtime start, run end) of up to 3 minutes each: about 6 minutes at worst.
LIVE_TIMING = Timing(poll_interval_seconds=3, timeout_seconds=180, savings_attempts=5)


class Savings(BaseModel):
    """Token savings for the run, as reported by Runta (not computed by this tool).

    Runta's own fields are called "estimated tokens": it counts the bytes it
    removed exactly and estimates the tokens from them.
    """

    tokens_before: int  # estimated tokens in the requests Runta compressed, before compression
    saved_tokens: int
    percent: float  # saved_tokens / tokens_before, as a percentage
    compressed_requests: int  # how many model requests Runta compressed


class LaunchResult(BaseModel):
    agent_id: str
    # The policies as Runta echoed them back after the PATCH: really configured.
    applied_idle_policy: dict
    applied_auto_shutdown_policy: dict
    savings: Savings | None  # None when Runta listed no savings, or reading them failed
    # True when the run succeeded but the savings could not be read from Runta.
    savings_read_failed: bool
    # The agent's reply to the first run, as Runta reports it (the run's `result`).
    # For a visitor's repo it is the summary. Model-written text: shown as plain text.
    answer: str | None = None


class NoModelProviderError(Exception):
    """There is no model provider: the user must add one in the Runta dashboard."""


class AgentMaybeCreatedError(Exception):
    """Runta did not confirm the create-agent request (no answer, or a server error).

    We have no agent id, so we cannot clean up. Runta may or may not have created
    the agent, and if it did, it has no suspend policy. The user must check.
    """


class LaunchError(Exception):
    """A failure after the agent was created. The message is safe to show.

    The flow has already asked Runta to delete the agent, so a half-set-up agent
    is not left running with Runta's expensive defaults. `delete_accepted` says
    whether Runta accepted that request; if not, the user must delete it by hand.
    """

    def __init__(self, reason: str, agent_id: str, delete_accepted: bool):
        super().__init__(reason)
        self.agent_id = agent_id
        self.delete_accepted = delete_accepted


class _StepFailed(Exception):
    """A step failed for a reason we describe ourselves. The message is safe to show."""


def launch(
    api: RuntaApi,
    plan: Plan,
    timing: Timing,
    on_created: Callable[[str], None] = lambda agent_id: None,
    on_step: Callable[[Step], None] = lambda step: None,
    policy_overrides: dict | None = None,
    prompt: str = SAMPLE_RUN_PROMPT,
    allowed_hosts: list[str] | None = None,
) -> LaunchResult:
    """Creates an agent, applies the budget policy, does one first run (`prompt`)
    and reads the token savings.

    `on_created` is told the agent id as soon as Runta confirms the agent. The
    public demo uses it to write the agent down for deletion before anything else
    can go wrong (see ledger.py). `on_step` is told each step as it starts, so the
    page can show progress. `policy_overrides` replace or add runtime policies in
    step 4: the public demo uses it to have Runta shut down and delete its agents.
    `prompt` is the first run's task: the fixed sample, or the task for a visitor's
    repo (repos.py). `allowed_hosts`, when given, locks the runtime's network to
    those hosts plus the model provider's own host (which the agent needs to think):
    used for a visitor's repo."""
    # 1. An agent needs a model provider, and the API cannot create one.
    providers = api.list_model_providers()
    if not providers:
        raise NoModelProviderError()

    # 2. Create the agent. Runta creates its runtime with expensive defaults
    #    (no suspend, no shutdown, token saving off), which step 4 fixes.
    #    If the request may have reached Runta but we got no clear answer (a timeout,
    #    a dropped connection, a 5xx such as the gateway 504 seen in the API test), an agent
    #    may exist even though we have no id for it. Only a 4xx is a clear "no".
    on_step("creating_agent")
    try:
        agent = api.create_agent(AGENT_NAME, providers[0]["id"])
    except httpx.TransportError as error:
        raise AgentMaybeCreatedError() from error
    except RuntaApiError as error:
        if error.status >= 500:
            raise AgentMaybeCreatedError() from error
        raise
    agent_id = agent["id"]

    try:
        # Inside the try: if writing it down fails, the agent is deleted right away.
        on_created(agent_id)

        # 3. Wait until the runtime is up. We also need its current revision for the PATCH.
        on_step("starting_runtime")
        runtime = _poll_until(
            read=lambda: api.get_runtime(agent["runtime_id"]),
            is_done=lambda r: r["status"] == "running",
            timing=timing,
            waiting_for="the runtime to start",
        )

        # 4. Apply the plan's suspend / shutdown policy and turn on all token saving.
        on_step("applying_policy")
        patched = api.patch_runtime_policy(
            agent["runtime_id"],
            runtime["revision"],
            {
                "idle_policy": plan.idle_policy,
                "auto_shutdown_policy": plan.auto_shutdown_policy,
                "llm_token_saving_policy": {
                    "json_array_enabled": True,
                    "log_enabled": True,
                    "search_results_enabled": True,
                    "git_diff_enabled": True,
                },
                **(policy_overrides or {}),
                **_network_lock(allowed_hosts, providers[0]),
            },
        )

        # 5. One run, then wait for it to end.
        on_step("first_run")
        run = api.create_run(agent_id, prompt)
        finished = _poll_until(
            read=lambda: api.get_run(agent_id, run["id"]),
            is_done=lambda r: r["status"] not in ("queued", "running"),
            timing=timing,
            waiting_for="the first run to finish",
        )
        if finished["status"] != "finished":
            raise _StepFailed("The first run did not finish successfully.")
    except Exception as error:
        # Do not leave a half-set-up agent behind: it would keep costing money,
        # possibly with no suspend or shutdown policy at all. Ask Runta to delete
        # it, then report the failure.
        delete_accepted = _try_delete_agent(api, agent_id)
        raise LaunchError(_safe_reason(error), agent_id, delete_accepted) from error

    # 6. Read what Runta reports it saved. From here on the agent is set up and the
    #    run succeeded, so a failure to read the numbers must NOT delete the agent.
    on_step("reading_savings")
    try:
        savings = _read_savings(api, agent["runtime_id"], timing)
        savings_read_failed = False
    except (RuntaApiError, httpx.HTTPError):
        savings = None
        savings_read_failed = True

    return LaunchResult(
        agent_id=agent_id,
        applied_idle_policy=patched["idle_policy"],
        applied_auto_shutdown_policy=patched["auto_shutdown_policy"],
        savings=savings,
        savings_read_failed=savings_read_failed,
        answer=_answer(finished),
    )


def summarize_savings(token_savings: dict) -> Savings | None:
    """Adds up the savings events. Returns None when there is nothing to report.

    The percentage covers only the model requests Runta compressed, because the
    API lists only those. It is NOT a percentage of every token in the run.
    """
    events = token_savings["events"]
    tokens_before = sum(event["estimated_tokens_before"] for event in events)
    saved_tokens = sum(event["saved_estimated_tokens"] for event in events)
    if tokens_before <= 0 or saved_tokens <= 0:
        return None
    return Savings(
        tokens_before=tokens_before,
        saved_tokens=saved_tokens,
        percent=saved_tokens / tokens_before * 100,
        compressed_requests=len(events),
    )


def _read_savings(api: RuntaApi, runtime_id: str, timing: Timing) -> Savings | None:
    for attempt in range(timing.savings_attempts):
        if attempt > 0:
            time.sleep(timing.poll_interval_seconds)
        savings = summarize_savings(api.get_token_savings(runtime_id))
        if savings:
            return savings
    return None


def _poll_until(read: Callable[[], dict], is_done: Callable[[dict], bool], timing: Timing, waiting_for: str) -> dict:
    """Calls `read` again and again until `is_done` says yes, or the timeout passes.

    A temporary failure (a 5xx answer or a network hiccup) counts as "not ready
    yet" and is retried: the API test saw a one-off 504 while a runtime was starting,
    and one hiccup should not throw away the whole setup.
    """
    deadline = time.monotonic() + timing.timeout_seconds
    while True:
        try:
            value = read()
            if is_done(value):
                return value
        except RuntaApiError as error:
            if error.status < 500:
                raise  # 4xx means our request is wrong; retrying will not help
        except httpx.TransportError:
            pass  # timeout or connection problem: try again
        if time.monotonic() >= deadline:
            raise _StepFailed(f"Timed out waiting for {waiting_for}.")
        time.sleep(timing.poll_interval_seconds)


def _try_delete_agent(api: RuntaApi, agent_id: str) -> bool:
    """Returns True when Runta accepted the delete request. Never raises."""
    try:
        api.delete_agent(agent_id)
        return True
    except Exception:
        return False


def _safe_reason(error: Exception) -> str:
    """A short reason that is safe to log and to show the user.

    Only our own fixed messages and Runta's status/code are passed on, never raw
    server text or arbitrary exception text.
    """
    if isinstance(error, _StepFailed):
        return str(error)
    if isinstance(error, RuntaApiError):
        return error.safe_summary() + "."
    if isinstance(error, httpx.TimeoutException):
        return "A request to Runta timed out."
    if isinstance(error, httpx.HTTPError):
        return "Could not reach Runta."
    return "An unexpected error happened."


MAX_ANSWER_CHARS = 600


def _answer(finished_run: dict) -> str | None:
    """The run's final reply, as Runta's docs say to read it (the completed run's
    `result`), cut to a length the page can show. None if there is none."""
    result = finished_run.get("result")
    if isinstance(result, dict):  # the shape is not documented: accept text or {"text": ...}
        result = result.get("text")
    if not isinstance(result, str) or not result.strip():
        return None
    return result.strip()[:MAX_ANSWER_CHARS]


def _network_lock(allowed_hosts: list[str] | None, provider: dict) -> dict:
    """An egress allowlist: `allowed_hosts` plus the model provider's host, or nothing.

    Checked live on 2026-12-07: with only GitHub's hosts allowed, the run failed at
    once ("403 egress host not allowed"); adding the provider's host
    (api.anthropic.com) let the agent work, reach GitHub, and not reach other sites.
    """
    if not allowed_hosts:
        return {}
    hosts = set(allowed_hosts)
    provider_host = urlparse(provider.get("base_url") or "").hostname
    if provider_host:
        hosts.add(provider_host)
    return {"egress_policy": {"mode": "allowlist", "allowed_hosts": sorted(hosts)}}
