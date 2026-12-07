"""Tailor's suggestion rules (docs/conversation-spec.md, "Push back"). Pure functions, no network."""

import pytest

from backend.planning.sizing import build_plan, parse_task_fields
from backend.planning.suggest import suggest


def fields(**changes):
    base = {"task_size": "S", "usage": "always_on", "budget_usd": 20, "runs_per_day": 1}
    return parse_task_fields({**base, **changes})


def titles(suggestion):
    return [change.title for change in suggestion.changes]


# --- Cost rule 1: paying for idle time --------------------------------------


def test_rule_1_short_runs_a_few_times_a_day_suggest_shutting_down_after_each_run():
    # The case from Frank's screenshot: Small, 1 run a day, always-on, $15.01 / month.
    asked = fields()
    suggestion = suggest(asked)

    assert titles(suggestion) == ["Shut down after each run"]
    why = suggestion.changes[0].why
    assert why.startswith("At 1 run a day, your task runs about 2 min a day")
    assert "other 23 h 58 min it sits idle" in why
    # Billing while idle is our assumption, and is worded as one.
    assert "we assume Runta still bills" in why
    assert suggestion.plan.fields.usage == "shut_down_after_run"
    assert suggestion.plan.estimate.cost_per_month_usd < build_plan(asked).estimate.cost_per_month_usd


@pytest.mark.parametrize(
    "case",
    [
        {"needs_state": True},  # it must keep state: shutting down would lose it
        {"runs_per_day": 4},  # not "a few times a day"
        {"task_size": "L"},  # ~30 min runs are not short
        {"usage": "shut_down_after_run"},  # already does it
        {"usage": "test"},
    ],
)
def test_rule_1_does_not_apply(case):
    suggestion = suggest(fields(budget_usd=None, **case))
    assert suggestion is None or "Shut down after each run" not in titles(suggestion)


# --- Cost rule 2: over budget -----------------------------------------------


def test_rule_2_over_budget_suggests_the_cheapest_setup_that_fits():
    # Large, 3 runs a day, always-on: about $58 a month against $20. Rule 1 does not apply (long runs).
    suggestion = suggest(fields(task_size="L", runs_per_day=3, budget_usd=20))
    assert titles(suggestion) == ["Shut down after each run"]
    assert "over your $20.00 budget" in suggestion.changes[0].why
    assert suggestion.plan.estimate.cost_per_month_usd <= 20


def test_rule_2_says_plainly_when_nothing_fits():
    suggestion = suggest(fields(task_size="L", runs_per_day=3, budget_usd=5))
    assert titles(suggestion) == ["This does not fit your budget"]
    assert suggestion.changes[0].applied is False
    assert suggestion.plan is None

    # A task that keeps state cannot shut down, so the plan itself is the cheapest.
    with_state = suggest(fields(needs_state=True, budget_usd=5))
    assert titles(with_state) == ["This does not fit your budget"]


# --- Cost rule 3: more runs than the task needs -----------------------------


def test_rule_3_reading_task_more_than_once_a_day_is_offered_once_a_day_as_a_condition():
    suggestion = suggest(fields(usage="shut_down_after_run", runs_per_day=3, task_kind="reading", budget_usd=None))
    assert titles(suggestion) == ["1 run a day"]
    assert suggestion.changes[0].why.startswith("If your sources update once a day")
    assert suggestion.plan.fields.runs_per_day == 1

    assert suggest(fields(usage="shut_down_after_run", runs_per_day=3, task_kind="other", budget_usd=None)) is None


def test_only_the_first_cost_rule_is_shown():
    # Rules 1 and 3 both apply; only rule 1 is shown.
    suggestion = suggest(fields(runs_per_day=3, task_kind="reading", budget_usd=None))
    assert titles(suggestion) == ["Shut down after each run"]


# --- Safety rules 4 and 5 ---------------------------------------------------


def test_rule_4_network_names_the_sites_when_known_and_is_not_applied():
    suggestion = suggest(fields(usage="test", task_kind="scraping", target_domains=["shop.example.com"]))
    assert titles(suggestion) == ["Network access only to the sites it works with"]
    change = suggestion.changes[0]
    assert "It only needs shop.example.com." in change.why
    assert "not applied in this prototype" in change.why
    assert change.applied is False
    assert suggestion.plan is None  # advice changes no price


def test_rule_5_secrets_never_asks_for_the_key():
    suggestion = suggest(fields(usage="test", needs_credentials=True))
    assert titles(suggestion) == ["Keep its login or key in Runta secrets"]
    assert "Never paste a key into this chat" in suggestion.changes[0].why
    assert suggestion.changes[0].applied is False


def test_one_cost_rule_plus_one_safety_rule_at_most():
    # Rule 1 applies, and both safety rules: rule 1 plus the network rule only.
    suggestion = suggest(fields(task_kind="scraping", needs_credentials=True, budget_usd=None))
    assert titles(suggestion) == ["Shut down after each run", "Network access only to the sites it works with"]
    assert suggestion.plan.fields.usage == "shut_down_after_run"


def test_no_rule_no_pushback():
    assert suggest(fields(usage="shut_down_after_run")) is None


# --- Taking suggestions one after another -----------------------------------


@pytest.mark.parametrize("task_kind", ["reading", "scraping", "other"])
@pytest.mark.parametrize("runs_per_day", [1, 3, 5, 24])
@pytest.mark.parametrize("task_size", ["S", "M", "L"])
def test_each_suggestion_is_cheaper_and_taking_them_ends(task_kind, runs_per_day, task_size):
    current = fields(task_kind=task_kind, runs_per_day=runs_per_day, task_size=task_size, budget_usd=None)
    for _ in range(5):
        suggestion = suggest(current)
        if suggestion is None or suggestion.plan is None:
            return  # nothing more to take
        assert suggestion.plan.estimate.cost_per_month_usd < build_plan(current).estimate.cost_per_month_usd
        current = suggestion.plan.fields
    pytest.fail("suggestions kept coming")


def test_rule_1_says_when_its_plan_is_still_over_budget():
    suggestion = suggest(fields(task_size="M", runs_per_day=3, task_kind="scraping", budget_usd=1))
    assert suggestion.changes[0].title == "Shut down after each run"
    assert "still be over your $1.00 budget" in suggestion.changes[0].why
