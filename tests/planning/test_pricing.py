"""The price constants and the cost math. Figures come from a real Runta bill on 2026-12-05."""

import pytest

from backend.planning import pricing


def test_unit_prices_reproduce_a_real_bill():
    # 374.22 vCPU-hours cost $18.86, 93.63 memory GiB-hours $1.52, 4494.75 disk GiB-hours $0.48.
    assert 374.222777777777778 * pricing.VCPU_HOUR_USD == pytest.approx(18.86, abs=0.005)
    assert 93.633126695963543 * pricing.MEMORY_GIB_HOUR_USD == pytest.approx(1.52)
    assert 4494.74666666666664 * pricing.DISK_GIB_HOUR_USD == pytest.approx(0.48)


def test_a_full_day_running_bills_all_three_resources():
    cost = pricing.estimate_cost_per_day(vcpus=1, memory_mib=1024, disk_gib=32, running_hours=24, suspended_hours=0)
    assert cost.vcpu_usd == pytest.approx(24 * pricing.VCPU_HOUR_USD)
    assert cost.memory_usd == pytest.approx(24 * pricing.MEMORY_GIB_HOUR_USD)
    assert cost.disk_usd == pytest.approx(32 * 24 * pricing.DISK_GIB_HOUR_USD)
    assert cost.total_usd == pytest.approx(cost.vcpu_usd + cost.memory_usd + cost.disk_usd)


def test_suspended_and_off_cost_nothing():
    """The assumption, from Runta's daily billing (not confirmed): idle time is free.
    Only running hours cost money. The test pins down what the code assumes."""
    suspended = pricing.estimate_cost_per_day(vcpus=2, memory_mib=2048, disk_gib=32, running_hours=0, suspended_hours=24)
    assert suspended.total_usd == 0
    off = pricing.estimate_cost_per_day(vcpus=2, memory_mib=2048, disk_gib=32, running_hours=0, suspended_hours=0)
    assert off.total_usd == 0
    running = pricing.estimate_cost_per_day(vcpus=2, memory_mib=2048, disk_gib=32, running_hours=1, suspended_hours=23)
    assert running.vcpu_usd > 0 and running.memory_usd > 0 and running.disk_usd > 0


def test_the_idle_assumption_matches_runtas_billing():
    # Runta's billing/usage over 7 days (read 2026-12-05), for a 4 vCPU, 1 GiB, 48 GiB runtime that
    # ran part of the time and was paused the rest (size from the dashboard, 2026-12-06).
    vcpu_hours, memory_gib_hours, disk_gib_hours = 374.222777777777778, 93.633126695963543, 4494.74666666666664
    hours_running = vcpu_hours / 4
    # Memory and disk were billed for the hours it ran, not for the hours it existed:
    assert memory_gib_hours / 1 == pytest.approx(hours_running, rel=0.01)
    assert disk_gib_hours / 48 == pytest.approx(hours_running, rel=0.01)
    # And the estimate gives the same day cost whether the rest of the day is spent
    # suspended or off: nothing for the idle part.
    suspended_rest = pricing.estimate_cost_per_day(4, 1024, 48, running_hours=17, suspended_hours=7)
    off_rest = pricing.estimate_cost_per_day(4, 1024, 48, running_hours=17, suspended_hours=0)
    assert suspended_rest.total_usd == off_rest.total_usd
    # Dec 4 was billed 342 + 27 + 9 cents; 17 h of running gives the same within rounding.
    assert suspended_rest.total_usd == pytest.approx(3.42 + 0.27 + 0.09, abs=0.05)


def test_bad_inputs_are_rejected():
    ok = dict(vcpus=2, memory_mib=1024, disk_gib=32, running_hours=1, suspended_hours=1)
    for bad in ({"disk_gib": 16}, {"disk_gib": 512}, {"vcpus": 0}, {"running_hours": 20, "suspended_hours": 5}, {"running_hours": -1}):
        with pytest.raises(ValueError):
            pricing.estimate_cost_per_day(**{**ok, **bad})


def test_days_budget_lasts():
    assert pricing.days_budget_lasts(30, 2) == 15
    with pytest.raises(ValueError):
        pricing.days_budget_lasts(30, 0)
