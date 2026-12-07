"""The rules that turn the four fields into a plan. Pure functions, no network."""

import pytest

from backend.planning import pricing

from backend.planning.sizing import TaskFields, build_plan, parse_task_fields


def fields(**changes) -> TaskFields:
    base = {"task_size": "S", "usage": "test", "budget_usd": 20, "runs_per_day": 1}
    return parse_task_fields({**base, **changes})


def test_missing_frequency_defaults_to_one_run_a_day_and_is_flagged():
    parsed = parse_task_fields({"task_size": "M", "usage": "always_on", "budget_usd": None, "runs_per_day": None})
    assert parsed.runs_per_day == 1
    assert parsed.runs_per_day_is_default is True
    assert parsed.budget_usd is None


@pytest.mark.parametrize(
    "bad",
    [
        {"task_size": "XL"},
        {"usage": "sometimes"},
        {"budget_usd": -5},
        {"budget_usd": float("inf")},
        {"runs_per_day": 0},
        {"runs_per_day": 100_000},
        {"runs_per_day": "many"},
    ],
)
def test_values_outside_the_fixed_choices_and_ranges_are_rejected(bad):
    with pytest.raises(ValueError):
        fields(**bad)


def test_size_maps_to_memory_and_disk_with_vcpu_fixed_at_2():
    assert (build_plan(fields(task_size="S")).memory_mib, build_plan(fields(task_size="S")).disk_gib) == (1024, 32)
    assert (build_plan(fields(task_size="M")).memory_mib, build_plan(fields(task_size="M")).disk_gib) == (2048, 32)
    assert (build_plan(fields(task_size="L")).memory_mib, build_plan(fields(task_size="L")).disk_gib) == (4096, 64)
    assert build_plan(fields(task_size="L")).vcpus == 2


def test_test_usage_suspends_fast_and_shuts_down_but_always_on_never_shuts_down():
    test = build_plan(fields(usage="test"))
    assert test.idle_policy == {"mode": "suspend_and_wakeup", "suspend_after_secs": 240}
    assert test.auto_shutdown_policy["mode"] == "enabled"

    always_on = build_plan(fields(usage="always_on"))
    assert always_on.idle_policy["mode"] == "suspend_and_wakeup"
    assert always_on.auto_shutdown_policy == {"mode": "disabled"}


@pytest.mark.parametrize("task_size", ["S", "M", "L"])
def test_shutdown_cutoff_leaves_room_for_a_whole_run_plus_30_minutes(task_size):
    # Auto-shutdown is a hard cutoff, so it must never be shorter than the run itself.
    plan = build_plan(fields(task_size=task_size, usage="test"))
    assert plan.auto_shutdown_policy == {"mode": "enabled", "after_seconds": (plan.run_minutes + 30) * 60}


def test_cost_grows_with_size_runs_and_always_on():
    base = build_plan(fields()).estimate.cost_per_month_usd
    assert build_plan(fields(task_size="L")).estimate.cost_per_month_usd > base
    assert build_plan(fields(runs_per_day=10)).estimate.cost_per_month_usd > base
    assert build_plan(fields(usage="always_on")).estimate.cost_per_month_usd > base


def test_monthly_cost_is_30_days_of_the_daily_cost():
    estimate = build_plan(fields()).estimate
    assert estimate.cost_per_month_usd == pytest.approx(estimate.cost_per_day_usd * 30)


def test_the_always_on_comparison_is_the_same_size_running_all_day():
    # M: 2 vCPU, 2 GiB memory and 32 GiB disk, billed 24 hours a day for 30 days.
    estimate = build_plan(fields(task_size="M")).estimate
    per_hour = 2 * pricing.VCPU_HOUR_USD + 2 * pricing.MEMORY_GIB_HOUR_USD + 32 * pricing.DISK_GIB_HOUR_USD
    assert estimate.always_on_cost_per_month_usd == pytest.approx(per_hour * 24 * 30)
    assert estimate.always_on_cost_per_month_usd > estimate.cost_per_month_usd


def test_over_budget_only_when_the_monthly_estimate_exceeds_the_budget():
    monthly = build_plan(fields()).estimate.cost_per_month_usd
    assert build_plan(fields(budget_usd=monthly + 1)).estimate.over_budget is False
    half = build_plan(fields(budget_usd=monthly / 2)).estimate
    assert half.over_budget is True
    assert half.days_budget_lasts == pytest.approx(15)  # half the monthly cost lasts 15 days


def test_no_budget_means_no_warning_and_no_days_figure():
    estimate = build_plan(fields(budget_usd=None)).estimate
    assert estimate.over_budget is False
    assert estimate.days_budget_lasts is None


def test_never_plans_more_than_24_hours_in_a_day():
    # 1000 long runs a day do not fit in a day; the cost must stop at a full day running.
    extreme = build_plan(fields(task_size="L", usage="always_on", runs_per_day=1000))
    full_day = build_plan(fields(task_size="L", usage="always_on", runs_per_day=500))
    assert extreme.estimate.cost_per_day_usd == pytest.approx(full_day.estimate.cost_per_day_usd)
    build_plan(fields(task_size="L", usage="test", runs_per_day=1000))  # must not raise
