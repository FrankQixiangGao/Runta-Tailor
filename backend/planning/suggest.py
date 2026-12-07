"""Tailor's suggestions: a cheaper or safer setup than the one the user asked for.

Fixed rules, in plain code (written down in docs/conversation-spec.md). The
language model does not write any of this: it only filled in the task fields.

Tailor fits the setup like a tailor: ONE suggestion at a time. The user takes it
("Accept") or says "Keep mine", and only then does the next one come. A topic the
user has answered never comes back, and there are at most MAX_SUGGESTIONS in all.
When no rule is left, the plan is "fitted".

The rules, in priority order (the first one that applies and is not answered yet):
  1. Paying for idle time: an always-on runtime with short runs, a few a day -> suspend
     after 4 idle minutes instead of 15 (the wait before suspending is billed as running).
  2. Over budget -> the cheapest setup that still does the task, or say it does not fit.
  3. More runs than the task needs: a reading task more than once a day -> once a day.
  4. Start small while trying: a trial run more than 3 times a day -> 1 run a day for a
     week first, then go up. (Shares its topic with 3: only one of them is ever shown.)
  5. Open network: a task that works with websites -> allow only those sites. (advice)
  6. Secrets: a task that needs a login or a key -> keep it in Runta secrets. (advice)
"""

from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel

from backend.planning import pricing
from backend.planning.sizing import (
    ALWAYS_ON_SUSPEND_AFTER_SECS,
    QUICK_SUSPEND_AFTER_SECS,
    SIZE_RULES,
    Plan,
    TaskFields,
    build_plan,
)

# What a suggestion is about. Two rules can propose the same thing (1 and 2 both
# say "suspend after 4 idle minutes"): they share a topic, so "Keep mine" on one
# also ends the other. Rules and topics are not one-to-one.
Topic = Literal["suspend", "budget", "runs", "network", "secrets"]

# "A few suggestions", not a sales pitch.
MAX_SUGGESTIONS = 3

# Rule 4: a trial that runs more often than this is offered "1 run a day first".
MAX_TRIAL_RUNS_PER_DAY = 3

# Rule 1: "a few runs a day" and "short runs" in numbers.
MAX_RUNS_FOR_QUICK_SUSPEND = 3
SHORT_RUN_MAX_MINUTES = 10  # Small and Medium tasks (see SIZE_RULES); Large runs ~30 min

NOT_APPLIED = "Recommended, not applied in this prototype."


class Change(BaseModel):
    topic: Topic
    title: str  # what changes, e.g. "Suspend after 4 idle minutes"
    why: str  # ONE sentence: the specific reason, shown on the card
    # The caveats (assumptions, "not applied in this prototype"), folded into the
    # card's "Details & assumptions" so the reason itself stays one line.
    details: str = ""
    # False for advice this prototype cannot apply (network, secrets, "does not fit").
    # Accepting it changes nothing in the plan.
    applied: bool = True


class Suggestion(BaseModel):
    change: Change
    # The plan with the change applied, or None when the change is advice only.
    plan: Plan | None


# A rule looks at the fields (and their plan) and returns None, or the change it
# suggests with the fields after that change (None for advice).
Rule = Callable[[TaskFields, Plan], "tuple[Change, TaskFields | None] | None"]


def suggest(fields: TaskFields, answered: Sequence[str] = ()) -> Suggestion | None:
    """The next suggestion, or None when the plan is fitted. Pure.

    `answered`: the topics the user already took or kept, in order.
    """
    answered = set(answered)  # a topic answered twice still counts once
    if len(answered) >= MAX_SUGGESTIONS:
        return None
    current = build_plan(fields)
    for rule in RULES:
        found = rule(fields, current)
        if found is None:
            continue
        change, suggested_fields = found
        if change.topic in answered:
            continue  # "Keep mine" is final; an accepted topic needs nothing more
        return Suggestion(change=change, plan=build_plan(suggested_fields) if suggested_fields else None)
    return None


# ---------------------------------------------------------------------------
# Cost rules. Each returns None, or (change, suggested fields or None).
# ---------------------------------------------------------------------------


def _paying_for_idle_time(fields: TaskFields, current: Plan) -> tuple[Change, TaskFields] | None:
    run_minutes = SIZE_RULES[fields.task_size]["run_minutes"]
    if not (
        fields.usage == "always_on"
        and not fields.quick_suspend
        and fields.runs_per_day <= MAX_RUNS_FOR_QUICK_SUSPEND
        and run_minutes <= SHORT_RUN_MAX_MINUTES
    ):
        return None
    # Idle time itself is assumed free (pricing.ASSUMED_BILLING). What costs money is the
    # wait after each run before the runtime suspends, billed as running. Suspending
    # sooner keeps it always-on (and its state), so nothing depends on a restart.
    busy_minutes = fields.runs_per_day * run_minutes
    up_minutes = fields.runs_per_day * (run_minutes + ALWAYS_ON_SUSPEND_AFTER_SECS / 60)
    up_minutes_after = fields.runs_per_day * (run_minutes + QUICK_SUSPEND_AFTER_SECS / 60)
    suggested = fields.model_copy(update={"quick_suspend": True})
    # Rule 1 wins over rule 2, so say here what rule 2 would have said.
    still_over_text = ""
    if build_plan(suggested).estimate.over_budget:
        still_over_text = f", and it would still be over your {_dollars(fields.budget_usd)} budget"
    change = Change(
        topic="suspend",
        title=f"Suspend after {QUICK_SUSPEND_AFTER_SECS // 60} idle minutes",
        why=(
            f"At {_runs_a_day(fields.runs_per_day)} it works about {_duration(busy_minutes)} a day but is up "
            f"about {_duration(up_minutes)}, waiting {ALWAYS_ON_SUSPEND_AFTER_SECS // 60} idle minutes after "
            f"each run before it suspends; suspending after {QUICK_SUSPEND_AFTER_SECS // 60} cuts that to about "
            f"{_duration(up_minutes_after)}{still_over_text}."
        ),
        details=(
            f"Assumes a suspended runtime costs nothing ({pricing.IDLE_BILLING_SOURCE}). It stays always-on "
            "and never shuts down, so it keeps its state. Run times are estimates."
        ),
    )
    return change, suggested


def _over_budget(fields: TaskFields, current: Plan) -> tuple[Change, TaskFields | None] | None:
    budget = fields.budget_usd
    if budget is None or current.estimate.cost_per_month_usd <= budget:
        return None
    cost = _dollars(current.estimate.cost_per_month_usd)

    # The cheapest setup that still does the task: same size and runs, suspending after
    # 4 idle minutes. (Shutting down saves nothing more: idle time is assumed free.)
    if fields.usage == "always_on" and not fields.quick_suspend:
        cheaper = fields.model_copy(update={"quick_suspend": True})
        cheaper_cost = build_plan(cheaper).estimate.cost_per_month_usd
        if cheaper_cost <= budget:
            change = Change(
                topic="suspend",
                title=f"Suspend after {QUICK_SUSPEND_AFTER_SECS // 60} idle minutes",
                why=(
                    f"This plan is about {cost} a month, over your {_dollars(budget)} budget; "
                    f"suspending after {QUICK_SUSPEND_AFTER_SECS // 60} idle minutes brings it to about "
                    f"{_dollars(cheaper_cost)}."
                ),
                details="Both figures are estimates.",
            )
            return change, cheaper
        cost = _dollars(cheaper_cost)

    change = Change(
        topic="budget",
        title="This does not fit your budget",
        why=f"Even the cheapest setup for this task is about {cost} a month, over your {_dollars(budget)} budget.",
        details="An estimate. Fewer runs or a bigger budget might fit.",
        applied=False,
    )
    return change, None


def _more_runs_than_needed(fields: TaskFields, current: Plan) -> tuple[Change, TaskFields] | None:
    # Worded as a condition, because only the user knows how often their sources change.
    # Not again if the chat already pushed back on it and the user answered.
    if fields.task_kind != "reading" or fields.runs_per_day <= 1 or fields.runs_per_day_confirmed:
        return None
    change = Change(topic="runs", title="1 run a day", why="If your sources update once a day, 1 run is enough.")
    return change, fields.model_copy(update={"runs_per_day": 1, "runs_per_day_is_default": False})


def _start_small_while_trying(fields: TaskFields, current: Plan) -> tuple[Change, TaskFields] | None:
    # Soft on purpose: not "you run too often", but "find out first if it is useful".
    if fields.usage != "test" or fields.runs_per_day <= MAX_TRIAL_RUNS_PER_DAY:
        return None
    change = Change(
        topic="runs",
        title="Try 1 run a day first",
        why=(
            "While you are trying it out, 1 run a day for a week shows whether it is useful; "
            f"go up to {_runs_a_day(fields.runs_per_day)} once it is."
        ),
        details="You can change runs per day on the plan at any time.",
    )
    return change, fields.model_copy(update={"runs_per_day": 1, "runs_per_day_is_default": False})


# ---------------------------------------------------------------------------
# Safety rules. Advice only: the change is not applied, so no new fields.
# ---------------------------------------------------------------------------


def _open_network(fields: TaskFields, current: Plan) -> tuple[Change, None] | None:
    if fields.task_kind != "scraping" and not fields.target_domains:
        return None
    sites = ", ".join(fields.target_domains) if fields.target_domains else "its target sites"
    change = Change(
        topic="network",
        title="Network access only to the sites it works with",
        why=f"It only needs {sites}; blocking the rest limits what a bad page can make the agent do.",
        details=NOT_APPLIED,
        applied=False,
    )
    return change, None


def _secrets(fields: TaskFields, current: Plan) -> tuple[Change, None] | None:
    if not fields.needs_credentials:
        return None
    change = Change(
        topic="secrets",
        title="Keep its login or key in Runta secrets",
        why="As a Runta secret it stays out of the task text and the logs; never paste a key into this chat.",
        details=NOT_APPLIED,
        applied=False,
    )
    return change, None


# In priority order. suggest() offers the first one that applies and is not answered.
RULES: list[Rule] = [
    _paying_for_idle_time,
    _over_budget,
    _more_runs_than_needed,
    _start_small_while_trying,
    _open_network,
    _secrets,
]


# ---------------------------------------------------------------------------
# Wording helpers
# ---------------------------------------------------------------------------


def _dollars(amount: float) -> str:
    return f"${amount:.2f}"


def _runs_a_day(runs: float) -> str:
    """1 -> "1 run a day", 3 -> "3 runs a day", 1/7 -> "0.14 runs a day"."""
    count = f"{runs:g}" if runs == int(runs) else f"{runs:.2f}"
    return f"{count} run{'' if runs == 1 else 's'} a day"


def _duration(minutes: float) -> str:
    """90 -> "1 h 30 min", 6 -> "6 min", 0.3 -> "under 1 min"."""
    minutes = round(minutes)
    if minutes < 1:
        return "under 1 min"
    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return f"{rest} min"
    if rest == 0:
        return f"{hours} h"
    return f"{hours} h {rest} min"
