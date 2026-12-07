"""Deterministic rules: the task fields -> a runtime plan and a cost estimate.

The language model only fills in the fields (see extract.py). Every number
that ends up in Runta or on screen is decided HERE, in plain code, so the result
is predictable and testable. All sizes and durations below are the author's
ESTIMATES, not measurements.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from backend.planning import pricing

# ---------------------------------------------------------------------------
# The task fields
# ---------------------------------------------------------------------------

# Used when the user does not say how often the task runs. Shown as an assumption.
DEFAULT_RUNS_PER_DAY = 1
# Upper bounds so a typo or a hostile input cannot produce absurd numbers.
MAX_RUNS_PER_DAY = 1000
MAX_BUDGET_USD = 1_000_000

# A website name such as "shop.example.com": lower-case letters, digits, dots and dashes.
# Domains come from the model and are shown on the page, so they are checked like any input.
Domain = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", max_length=100)]
MAX_DOMAINS = 10


class TaskFields(BaseModel):
    """The task fields, validated. Pydantic rejects anything outside these rules."""

    # strict: no silent conversions (the text "3" is not accepted as the number 3).
    # forbid: an unknown key is an error, not silently dropped.
    model_config = ConfigDict(strict=True, allow_inf_nan=False, extra="forbid")

    task_size: Literal["S", "M", "L"]
    # How the runtime lives between runs:
    # - always_on: never shuts down, suspends when idle.
    # - shut_down_after_run: shuts down after each run.
    # - test: a trial. Same policies as shut_down_after_run, labelled differently.
    # The chat picks one by fixed rules (conversation.py, pick_lifetime); the user can change it.
    usage: Literal["always_on", "shut_down_after_run", "test"]
    # Monthly budget in USD, or None when the user gave none.
    budget_usd: float | None = Field(default=None, ge=0, le=MAX_BUDGET_USD)
    runs_per_day: float = Field(gt=0, le=MAX_RUNS_PER_DAY)
    # True when the user did not say how often it runs and we assumed the default.
    runs_per_day_is_default: bool = False
    # True when the chat already pushed back on the frequency and the user answered:
    # the plan card does not make the same suggestion again (suggest.py).
    runs_per_day_confirmed: bool = False
    # The frequency the user first asked for, when they lowered it after the chat's
    # push-back ("1000 times a day" -> "24 should be good"). The plan card counts it as
    # an accepted change. None: no such change.
    runs_per_day_lowered_from: float | None = Field(default=None, gt=0, le=MAX_RUNS_PER_DAY)
    # What kind of work it is. Only used to pick Tailor's suggestions (suggest.py).
    # reading = reads or summarizes content; scraping = collects data from websites.
    task_kind: Literal["reading", "scraping", "other"] = "other"
    # Always-on only: suspend after 4 idle minutes instead of 15 (Tailor's rule 1).
    quick_suspend: bool = False
    # Whether it needs a login, an API key or private repo access. Used by suggest.py.
    needs_credentials: bool = False
    # The websites it works with, when the user named them. Used by suggest.py.
    target_domains: list[Domain] = Field(default_factory=list, max_length=MAX_DOMAINS)

    @model_validator(mode="before")
    @classmethod
    def _assume_default_runs_per_day(cls, data):
        """No frequency given -> assume the default, and remember that we assumed it.

        Done here, before the checks, so every way in (the chat, a request body)
        gets the same rule."""
        if isinstance(data, dict) and data.get("runs_per_day") is None:
            return {**data, "runs_per_day": DEFAULT_RUNS_PER_DAY, "runs_per_day_is_default": True}
        return data


def parse_task_fields(raw: dict) -> TaskFields:
    """Checks untrusted input (model output or a browser request).

    Raises pydantic.ValidationError (a ValueError) on anything unexpected.
    """
    return TaskFields.model_validate(raw)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

# Agent-created runtimes always get 2 vCPU and it cannot be changed afterwards
# (observed in a manual API test on 2026-12-05). Why is unknown: an open question for Runta.
AGENT_VCPUS = 2

# Size rules. The author's ESTIMATES.
# Examples: S = daily email summary, M = small scraping script,
# L = clone a big company repo and run its tests.
# `run_minutes` is how long one run is assumed to keep the runtime busy.
SIZE_RULES = {
    "S": {"memory_mib": 1024, "disk_gib": 32, "run_minutes": 2},
    "M": {"memory_mib": 2048, "disk_gib": 32, "run_minutes": 10},
    "L": {"memory_mib": 4096, "disk_gib": 64, "run_minutes": 30},
}

# Idle seconds before suspend. 240 s was seen working in a manual API test on 2026-12-05.
# Quick: for trials, runtimes that shut down after each run, and always-on runtimes that
# took Tailor's "suspend after 4 idle minutes". Default always-on: 15 minutes, so a
# runtime someone is still using does not suspend under them.
QUICK_SUSPEND_AFTER_SECS = 240
ALWAYS_ON_SUSPEND_AFTER_SECS = 900

# Auto-shutdown is a HARD cutoff: Runta shuts the runtime down this long after it
# started running, busy or not (observed on 2026-12-05). So the cutoff must leave
# room for one whole run, plus this buffer, or it would kill a long task midway.
TEST_SHUTDOWN_BUFFER_MINUTES = 30


def policies_for(usage: str, run_minutes: int, quick_suspend: bool = False) -> tuple[dict, dict]:
    """Returns (idle_policy, auto_shutdown_policy) in the shape the Runta API takes.

    - test and shut_down_after_run: suspend quickly (4 idle minutes), and shut down
      after one run plus the buffer, a hard stop for a run that never ends. Idle time
      is counted as free (pricing.ASSUMED_BILLING), so the saving is the quicker suspend.
    - always_on: suspend when idle (after 15 minutes, or 4 with quick_suspend), never
      shut down.
    UNVERIFIED (a question for Runta): whether a suspended runtime wakes up when
    a new run is posted, and whether a shut-down one restarts by itself.
    """
    if usage == "always_on":
        suspend_after = QUICK_SUSPEND_AFTER_SECS if quick_suspend else ALWAYS_ON_SUSPEND_AFTER_SECS
        return (
            {"mode": "suspend_and_wakeup", "suspend_after_secs": suspend_after},
            {"mode": "disabled"},
        )
    return (
        {"mode": "suspend_and_wakeup", "suspend_after_secs": QUICK_SUSPEND_AFTER_SECS},
        {"mode": "enabled", "after_seconds": (run_minutes + TEST_SHUTDOWN_BUFFER_MINUTES) * 60},
    )


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


class CostEstimate(BaseModel):
    cost_per_day_usd: float
    cost_per_month_usd: float
    # The same size left running 24 hours a day with no auto-suspend: what a fresh
    # agent does by default (seen on 2026-12-05). Shown next to the plan's cost.
    always_on_cost_per_month_usd: float
    budget_usd: float | None  # None when the user gave no budget
    over_budget: bool
    days_budget_lasts: float | None  # None when there is no budget


class Plan(BaseModel):
    fields: TaskFields
    vcpus: int
    memory_mib: int
    disk_gib: int
    idle_policy: dict
    auto_shutdown_policy: dict
    # Assumed busy minutes per run (estimate), shown so the user can see the assumption.
    run_minutes: int
    estimate: CostEstimate


def build_plan(fields: TaskFields) -> Plan:
    """Turns the task fields into the full plan. Pure: no network, no clock."""
    size = SIZE_RULES[fields.task_size]
    run_minutes = size["run_minutes"]
    idle_policy, auto_shutdown_policy = policies_for(fields.usage, run_minutes, fields.quick_suspend)
    idle_minutes = idle_policy["suspend_after_secs"] / 60

    # Each run keeps the runtime up for the run itself plus the idle wait before
    # it suspends. A day has only 24 hours, so cap it.
    running_hours = min(
        pricing.HOURS_PER_DAY,
        fields.runs_per_day * (run_minutes + idle_minutes) / 60,
    )

    # What happens the rest of the day:
    # - always_on: suspended all the time it is not running.
    # - otherwise: after each run it stays suspended until the shutdown cutoff, then it is off.
    # With idle time counted as free, suspended and off cost the same (nothing); the split
    # is kept so a different billing assumption only needs pricing.ASSUMED_BILLING changed.
    suspended_hours = pricing.HOURS_PER_DAY - running_hours
    if auto_shutdown_policy["mode"] == "enabled":
        cutoff_minutes = auto_shutdown_policy["after_seconds"] / 60
        suspended_minutes_per_run = cutoff_minutes - run_minutes - idle_minutes
        suspended_hours = min(suspended_hours, fields.runs_per_day * suspended_minutes_per_run / 60)

    cost_per_day = pricing.estimate_cost_per_day(
        vcpus=AGENT_VCPUS,
        memory_mib=size["memory_mib"],
        disk_gib=size["disk_gib"],
        running_hours=running_hours,
        suspended_hours=suspended_hours,
    ).total_usd
    cost_per_month = cost_per_day * pricing.DAYS_PER_MONTH

    # For comparison: the same size, never suspended and never shut down.
    always_on_cost_per_month = pricing.DAYS_PER_MONTH * pricing.estimate_cost_per_day(
        vcpus=AGENT_VCPUS,
        memory_mib=size["memory_mib"],
        disk_gib=size["disk_gib"],
        running_hours=pricing.HOURS_PER_DAY,
        suspended_hours=0,
    ).total_usd

    budget = fields.budget_usd
    return Plan(
        fields=fields,
        vcpus=AGENT_VCPUS,
        memory_mib=size["memory_mib"],
        disk_gib=size["disk_gib"],
        idle_policy=idle_policy,
        auto_shutdown_policy=auto_shutdown_policy,
        run_minutes=run_minutes,
        estimate=CostEstimate(
            cost_per_day_usd=cost_per_day,
            cost_per_month_usd=cost_per_month,
            always_on_cost_per_month_usd=always_on_cost_per_month,
            budget_usd=budget,
            over_budget=budget is not None and cost_per_month > budget,
            days_budget_lasts=None if budget is None else pricing.days_budget_lasts(budget, cost_per_day),
        ),
    )
