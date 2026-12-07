"""Deterministic rules: the four task fields -> a runtime plan and a cost estimate.

The language model only fills in the four fields (see extract.py). Every number
that ends up in Runta or on screen is decided HERE, in plain code, so the result
is predictable and testable. All sizes and durations below are the author's
ESTIMATES, not measurements.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.planning import pricing

# ---------------------------------------------------------------------------
# The four fields
# ---------------------------------------------------------------------------

# Used when the user does not say how often the task runs. Shown as an assumption.
DEFAULT_RUNS_PER_DAY = 1
# Upper bounds so a typo or a hostile input cannot produce absurd numbers.
MAX_RUNS_PER_DAY = 1000
MAX_BUDGET_USD = 1_000_000


class TaskFields(BaseModel):
    """The four fields, validated. Pydantic rejects anything outside these rules."""

    # strict: no silent conversions (the text "3" is not accepted as the number 3).
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    task_size: Literal["S", "M", "L"]
    usage: Literal["always_on", "test"]
    # Monthly budget in USD, or None when the user gave none.
    budget_usd: float | None = Field(default=None, ge=0, le=MAX_BUDGET_USD)
    runs_per_day: float = Field(gt=0, le=MAX_RUNS_PER_DAY)
    # True when the user did not say how often it runs and we assumed the default.
    runs_per_day_is_default: bool = False


def parse_task_fields(raw: dict) -> TaskFields:
    """Checks untrusted input (model output or a browser request).

    Raises pydantic.ValidationError (a ValueError) on anything unexpected.
    """
    data = dict(raw)
    # No frequency given -> assume the default, and remember that we assumed it.
    if data.get("runs_per_day") is None:
        data["runs_per_day"] = DEFAULT_RUNS_PER_DAY
        data["runs_per_day_is_default"] = True
    return TaskFields.model_validate(data)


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
TEST_SUSPEND_AFTER_SECS = 240
ALWAYS_ON_SUSPEND_AFTER_SECS = 900

# Auto-shutdown is a HARD cutoff: Runta shuts the runtime down this long after it
# started running, busy or not (observed on 2026-12-05). So the cutoff must leave
# room for one whole run, plus this buffer, or it would kill a long task midway.
TEST_SHUTDOWN_BUFFER_MINUTES = 30


def policies_for(usage: str, run_minutes: int) -> tuple[dict, dict]:
    """Returns (idle_policy, auto_shutdown_policy) in the shape the Runta API takes.

    - test: suspend quickly, and shut down after one run plus the buffer, so a
      forgotten test runtime stops costing money.
    - always_on: suspend when idle, never shut down.
    UNVERIFIED (a question for Runta): whether a suspended runtime wakes up when
    a new run is posted, and whether a shut-down one restarts by itself.
    """
    if usage == "always_on":
        return (
            {"mode": "suspend_and_wakeup", "suspend_after_secs": ALWAYS_ON_SUSPEND_AFTER_SECS},
            {"mode": "disabled"},
        )
    return (
        {"mode": "suspend_and_wakeup", "suspend_after_secs": TEST_SUSPEND_AFTER_SECS},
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
    """Turns the four fields into the full plan. Pure: no network, no clock."""
    size = SIZE_RULES[fields.task_size]
    run_minutes = size["run_minutes"]
    idle_policy, auto_shutdown_policy = policies_for(fields.usage, run_minutes)
    idle_minutes = idle_policy["suspend_after_secs"] / 60

    # Each run keeps the runtime up for the run itself plus the idle wait before
    # it suspends. A day has only 24 hours, so cap it.
    running_hours = min(
        pricing.HOURS_PER_DAY,
        fields.runs_per_day * (run_minutes + idle_minutes) / 60,
    )

    # What happens the rest of the day:
    # - always_on: suspended all the time it is not running.
    # - test: after each run it stays suspended until the shutdown cutoff, then it is off.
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
