"""Tailor's suggestions (docs/conversation-spec.md, "Push back"): one at a time,
at most three, and a topic the user answered never comes back. Pure, no network."""

import pytest

from backend.planning.sizing import build_plan, parse_task_fields
from backend.planning.suggest import MAX_SUGGESTIONS, suggest


def fields(**changes):
    base = {"task_size": "S", "usage": "always_on", "budget_usd": 20, "runs_per_day": 1}
    return parse_task_fields({**base, **changes})


def fit(asked, answer="accept"):
    """Plays the whole fitting: answers every suggestion the same way. Returns the
    suggestions shown, in order, and the fields at the end."""
    shown, answered, current = [], [], asked
    while (suggestion := suggest(current, answered)) is not None:
        shown.append(suggestion)
        answered.append(suggestion.change.topic)
        if answer == "accept" and suggestion.plan is not None:
            current = suggestion.plan.fields
    return shown, current


# --- Each rule fires on its own ---------------------------------------------


def test_rule_1_short_runs_a_few_times_a_day_suggest_suspending_sooner():
    # Small, 1 run a day, always-on.
    asked = fields()
    suggestion = suggest(asked)

    assert suggestion.change.title == "Suspend after 4 idle minutes"
    assert suggestion.change.why == (
        "At 1 run a day it works about 2 min a day but is up about 17 min, waiting 15 idle minutes "
        "after each run before it suspends; suspending after 4 cuts that to about 6 min."
    )
    # Idle time being free is our assumption, and the details say where it comes from.
    assert "costs nothing (based on Runta's daily billing" in suggestion.change.details
    # It stays always-on: nothing depends on a shut-down runtime restarting.
    assert (suggestion.plan.fields.usage, suggestion.plan.fields.quick_suspend) == ("always_on", True)
    assert suggestion.plan.idle_policy["suspend_after_secs"] == 240
    assert suggestion.plan.auto_shutdown_policy == {"mode": "disabled"}
    assert suggestion.plan.estimate.cost_per_month_usd < build_plan(asked).estimate.cost_per_month_usd


@pytest.mark.parametrize(
    "case",
    [
        {"quick_suspend": True},  # already does it
        {"runs_per_day": 4},  # not "a few times a day"
        {"task_size": "L"},  # ~30 min runs are not short
        {"usage": "shut_down_after_run"},  # already does it
        {"usage": "test"},
    ],
)
def test_rule_1_does_not_apply(case):
    suggestion = suggest(fields(budget_usd=None, **case))
    assert suggestion is None or suggestion.change.topic != "suspend"


def test_rule_1_says_when_its_plan_is_still_over_budget():
    suggestion = suggest(fields(task_size="M", runs_per_day=3, task_kind="scraping", budget_usd=2))
    assert suggestion.change.why.endswith("and it would still be over your $2.00 budget.")


def test_rule_2_over_budget_suggests_the_cheapest_setup_that_fits():
    # Large, 3 runs a day, always-on: about $11.65 a month against $10. Rule 1 does not apply (long runs).
    suggestion = suggest(fields(task_size="L", runs_per_day=3, budget_usd=10))
    assert suggestion.change.title == "Suspend after 4 idle minutes"
    assert "over your $10.00 budget" in suggestion.change.why
    assert suggestion.plan.estimate.cost_per_month_usd <= 10


def test_rule_2_says_plainly_when_nothing_fits():
    suggestion = suggest(fields(task_size="L", runs_per_day=3, budget_usd=5))  # suspend after 4 min: about $8.80
    assert suggestion.change.title == "This does not fit your budget"
    assert suggestion.change.applied is False
    assert suggestion.plan is None

    # Already suspending after 4 minutes: the plan itself is the cheapest.
    assert suggest(fields(quick_suspend=True, budget_usd=0.1)).change.topic == "budget"


def test_rule_3_reading_task_more_than_once_a_day_is_offered_once_a_day_as_a_condition():
    suggestion = suggest(fields(usage="shut_down_after_run", runs_per_day=3, task_kind="reading", budget_usd=None))
    assert suggestion.change.title == "1 run a day"
    assert suggestion.change.why.startswith("If your sources update once a day")
    assert suggestion.plan.fields.runs_per_day == 1

    assert suggest(fields(usage="shut_down_after_run", runs_per_day=3, task_kind="other", budget_usd=None)) is None


def test_rule_4_network_names_the_sites_when_known_and_is_advice_only():
    suggestion = suggest(fields(usage="test", task_kind="scraping", target_domains=["shop.example.com"]))
    assert suggestion.change.title == "Network access only to the sites it works with"
    assert suggestion.change.why.startswith("It only needs shop.example.com;")
    assert "not applied in this prototype" in suggestion.change.details
    assert suggestion.change.applied is False
    assert suggestion.plan is None  # advice changes no price


def test_rule_5_secrets_never_asks_for_the_key():
    suggestion = suggest(fields(usage="test", needs_credentials=True))
    assert suggestion.change.title == "Keep its login or key in Runta secrets"
    assert "never paste a key into this chat" in suggestion.change.why
    assert suggestion.change.applied is False


@pytest.mark.parametrize(
    "case",
    [
        {},
        {"task_size": "L", "runs_per_day": 3, "budget_usd": 10},
        {"task_size": "L", "runs_per_day": 3, "budget_usd": 5},
        {"usage": "shut_down_after_run", "runs_per_day": 3, "task_kind": "reading"},
        {"usage": "test", "task_kind": "scraping"},
        {"usage": "test", "needs_credentials": True},
    ],
)
def test_every_reason_is_one_sentence(case):
    # The card shows the reason on one line; caveats go to `details`.
    why = suggest(fields(**case)).change.why
    assert why.count(". ") == 0 and why.endswith("."), why


# --- One at a time, at most three, "Keep mine" is final ----------------------


def test_one_suggestion_at_a_time_in_priority_order():
    # Rules 1, 3 and 5 all apply. Accepting each brings the next.
    asked = fields(runs_per_day=3, task_kind="reading", needs_credentials=True, budget_usd=None)
    shown, final = fit(asked)
    assert [s.change.title for s in shown] == [
        "Suspend after 4 idle minutes",
        "1 run a day",
        "Keep its login or key in Runta secrets",
    ]
    assert (final.quick_suspend, final.runs_per_day) == (True, 1)


def test_keep_mine_is_final_the_topic_never_comes_back():
    asked = fields(runs_per_day=3, task_kind="reading", budget_usd=None)
    shown, final = fit(asked, answer="keep")
    topics = [s.change.topic for s in shown]
    assert topics == ["suspend", "runs"]  # each once, then fitted
    assert final == asked  # nothing changed

    # Rule 2 proposes the same thing as rule 1 ("suspend sooner"): keeping mine ends both.
    assert suggest(fields(budget_usd=0.5), ["suspend"]) is None  # over $0.50, but suspending sooner would fit


def test_at_most_three_suggestions():
    asked = fields(task_size="M", runs_per_day=3, task_kind="scraping", needs_credentials=True, budget_usd=1)
    shown, _ = fit(asked, answer="keep")
    assert len(shown) == MAX_SUGGESTIONS


def test_no_rule_no_pushback_the_plan_is_fitted_at_once():
    assert suggest(fields(usage="shut_down_after_run")) is None


@pytest.mark.parametrize("task_kind", ["reading", "scraping", "other"])
@pytest.mark.parametrize("runs_per_day", [1, 3, 5, 24])
@pytest.mark.parametrize("task_size", ["S", "M", "L"])
def test_every_accepted_change_lowers_the_cost_and_fitting_ends(task_kind, runs_per_day, task_size):
    current = fields(task_kind=task_kind, runs_per_day=runs_per_day, task_size=task_size, budget_usd=None)
    shown, _ = fit(current)
    assert len(shown) <= MAX_SUGGESTIONS
    for suggestion in shown:
        if suggestion.plan is not None:
            before = build_plan(current).estimate.cost_per_month_usd
            assert suggestion.plan.estimate.cost_per_month_usd < before
            current = suggestion.plan.fields


def test_a_topic_sent_twice_counts_once():
    asked = fields(runs_per_day=3, task_kind="reading", needs_credentials=True, budget_usd=None)
    assert suggest(asked, ["network", "network", "network"]) is not None


def test_rule_4_a_busy_trial_is_offered_to_start_with_one_run_a_day():
    # The case Frank hit: trying out an article summarizer 10 times a day, well under budget.
    suggestion = suggest(fields(usage="test", runs_per_day=10, task_kind="other", budget_usd=20))
    assert suggestion.change.title == "Try 1 run a day first"
    assert suggestion.change.why.endswith("go up to 10 runs a day once it is.")
    assert suggestion.plan.fields.runs_per_day == 1

    # A few runs a day is fine while trying, and a long-running task is not a trial.
    assert suggest(fields(usage="test", runs_per_day=3, budget_usd=None)) is None
    assert suggest(fields(usage="shut_down_after_run", runs_per_day=10, budget_usd=None)) is None
    # Rule 3 and rule 4 share a topic: "Keep mine" on one ends both.
    assert suggest(fields(usage="test", runs_per_day=10, budget_usd=None), ["runs"]) is None


def test_the_card_does_not_repeat_a_frequency_push_back_the_chat_already_made():
    asked = fields(task_kind="reading", usage="always_on", runs_per_day=10, quick_suspend=True)
    assert suggest(asked, ()).change.topic == "runs"
    answered = fields(task_kind="reading", usage="always_on", runs_per_day=10, quick_suspend=True, runs_per_day_confirmed=True)
    first = suggest(answered, ())
    assert first is None or first.change.topic != "runs"
