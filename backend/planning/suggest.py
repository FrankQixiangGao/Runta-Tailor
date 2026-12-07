"""Tailor's suggestion: a cheaper or safer setup than the one the user asked for.

Fixed rules, in plain code (written down in docs/conversation-spec.md). The
language model does not write any of this: it only filled in the task fields.
Each rule gives a short title and a specific reason, so the user learns why, and
can still keep their own setup.

At most ONE cost rule (the first that applies) and, in addition, at most ONE
safety rule (the first that applies):

Cost rules, in priority order
  1. Paying for idle time: short runs, a few a day, never shut down -> shut down after each run.
  2. Over budget -> the cheapest setup that still does the task, or say it does not fit.
  3. More runs than the task needs: a reading task more than once a day -> once a day.
Safety rules, in priority order (advice only: this prototype does not apply them)
  4. Open network: a task that works with websites -> allow only those sites.
  5. Secrets: a task that needs a login or a key -> keep it in Runta secrets.
"""

from pydantic import BaseModel

from backend.planning import pricing
from backend.planning.sizing import SIZE_RULES, Plan, TaskFields, build_plan

# Rule 1: "a few runs a day" and "short runs" in numbers.
MAX_RUNS_FOR_SHUT_DOWN = 3
SHORT_RUN_MAX_MINUTES = 10  # Small and Medium tasks (see SIZE_RULES); Large runs ~30 min

NOT_APPLIED = "Recommended, not applied in this prototype."


class Change(BaseModel):
    title: str  # what changes, e.g. "Shut down after each run"
    why: str  # one specific reason
    # False for advice this prototype cannot apply (network, secrets, "does not fit").
    # It is shown, but it does not change the suggested plan.
    applied: bool = True


class Suggestion(BaseModel):
    changes: list[Change]
    # The plan with the applied change, or None when no change can be applied.
    plan: Plan | None


def suggest(fields: TaskFields) -> Suggestion | None:
    """Tailor's suggestion for these fields, or None when no rule applies. Pure."""
    current = build_plan(fields)

    # The first cost rule that applies, if any. Each returns (change, suggested fields).
    cost = _paying_for_idle_time(fields) or _over_budget(fields, current) or _more_runs_than_needed(fields)
    # The first safety rule that applies, if any.
    safety = _open_network(fields) or _secrets(fields)

    changes = [change for change in (cost[0] if cost else None, safety) if change is not None]
    if not changes:
        return None
    suggested_fields = cost[1] if cost else None
    return Suggestion(changes=changes, plan=build_plan(suggested_fields) if suggested_fields else None)


# ---------------------------------------------------------------------------
# Cost rules. Each returns None, or (change, suggested fields or None).
# ---------------------------------------------------------------------------


def _paying_for_idle_time(fields: TaskFields) -> tuple[Change, TaskFields] | None:
    run_minutes = SIZE_RULES[fields.task_size]["run_minutes"]
    if not (
        fields.usage == "always_on"
        and not fields.needs_state
        and fields.runs_per_day <= MAX_RUNS_FOR_SHUT_DOWN
        and run_minutes <= SHORT_RUN_MAX_MINUTES
    ):
        return None
    busy_minutes = fields.runs_per_day * run_minutes
    idle_minutes = pricing.HOURS_PER_DAY * 60 - busy_minutes
    change = Change(
        title="Shut down after each run",
        why=(
            f"At {_runs_a_day(fields.runs_per_day)}, your task runs about {_duration(busy_minutes)} a day "
            f"(estimate). The other {_duration(idle_minutes)} it sits idle, and we assume Runta still bills "
            "an idle runtime for memory and disk. This also assumes Runta starts it again for the next run "
            "(not verified yet)."
        ),
    )
    suggested = fields.model_copy(update={"usage": "shut_down_after_run"})
    still_over = build_plan(suggested).estimate
    if still_over.over_budget:
        # Rule 1 wins over rule 2, so say here what rule 2 would have said.
        change.why += f" Even so, it would still be over your {_dollars(still_over.budget_usd)} budget."
    return change, suggested


def _over_budget(fields: TaskFields, current: Plan) -> tuple[Change, TaskFields | None] | None:
    budget = fields.budget_usd
    if budget is None or current.estimate.cost_per_month_usd <= budget:
        return None
    cost = _dollars(current.estimate.cost_per_month_usd)

    # The cheapest setup that still does the task: same size and runs, shut down
    # between runs. Not possible when it must keep state, or when it already shuts down.
    if fields.usage == "always_on" and not fields.needs_state:
        cheaper = fields.model_copy(update={"usage": "shut_down_after_run"})
        cheaper_cost = build_plan(cheaper).estimate.cost_per_month_usd
        if cheaper_cost <= budget:
            change = Change(
                title="Shut down after each run",
                why=(
                    f"This plan is about {cost} a month, over your {_dollars(budget)} budget. "
                    f"Shutting down after each run brings it to about {_dollars(cheaper_cost)} (estimate)."
                ),
            )
            return change, cheaper
        cost = _dollars(cheaper_cost)

    change = Change(
        title="This does not fit your budget",
        why=(
            f"The cheapest setup that still does this task is about {cost} a month (estimate), "
            f"over your {_dollars(budget)} budget. Fewer runs or a bigger budget might fit."
        ),
        applied=False,
    )
    return change, None


def _more_runs_than_needed(fields: TaskFields) -> tuple[Change, TaskFields] | None:
    # Worded as a condition, because only the user knows how often their sources change.
    if fields.task_kind != "reading" or fields.runs_per_day <= 1:
        return None
    change = Change(title="1 run a day", why="If your sources update once a day, 1 run is enough.")
    return change, fields.model_copy(update={"runs_per_day": 1, "runs_per_day_is_default": False})


# ---------------------------------------------------------------------------
# Safety rules. Advice only: each returns None or a change that is not applied.
# ---------------------------------------------------------------------------


def _open_network(fields: TaskFields) -> Change | None:
    if fields.task_kind != "scraping" and not fields.target_domains:
        return None
    sites = ", ".join(fields.target_domains) if fields.target_domains else "its target sites"
    return Change(
        title="Network access only to the sites it works with",
        why=f"It only needs {sites}. Blocking the rest limits what a bad page can make the agent do. {NOT_APPLIED}",
        applied=False,
    )


def _secrets(fields: TaskFields) -> Change | None:
    if not fields.needs_credentials:
        return None
    return Change(
        title="Keep its login or key in Runta secrets",
        why=(
            "Your task needs a login or a key. Stored as a Runta secret, it stays out of the task text and "
            f"the logs. Never paste a key into this chat. {NOT_APPLIED}"
        ),
        applied=False,
    )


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
