"""Cost estimates for a Runta runtime configuration. Pure math, no network.

Everything here is an ESTIMATE. The Runta API returns no per-runtime dollar figure
(checked by hand on 2026-12-05), so these numbers are unit prices times size times hours.
Nothing is rounded here: rounding is done where the number is shown.
"""

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Unit prices (USD per unit-hour). ALL ARE ESTIMATES.
# ---------------------------------------------------------------------------

# USD per vCPU-hour.
# Source: Runta's public price list, checked 2026-12-05. It matches a real bill:
# 374.22 vCPU-hours x $0.0504 = $18.86, the amount Runta's billing API reported.
VCPU_HOUR_USD = 0.0504

# USD per GiB-hour of memory. Derived, not a published price.
# Source: Runta's billing API on 2026-12-05 (GET .../billing/usage): `runta_memory_gib_hours`
# cost 152 cents for 93.633126695963543 GiB-hours, about $0.01623 each.
# The cents are rounded, so this can be off by about 0.3%.
MEMORY_GIB_HOUR_USD = 1.52 / 93.633126695963543

# USD per GiB-hour of disk. Derived, not a published price.
# Source: Runta's billing API on 2026-12-05 (GET .../billing/usage): `runta_disk_gib_hours`
# cost 48 cents for 4494.74666666666664 GiB-hours, about $0.000107 each.
# The cents are rounded, so this can be off by about 1%.
DISK_GIB_HOUR_USD = 0.48 / 4494.74666666666664

MIB_PER_GIB = 1024
HOURS_PER_DAY = 24
# Days used to turn a daily estimate into a monthly one.
DAYS_PER_MONTH = 30
# The date the unit prices above were taken. Shown next to every dollar figure.
PRICES_AS_OF = "2026-12-05"

# Disk limits from Runta's API reference for creating a runtime ("32-256").
MIN_DISK_GIB = 32
MAX_DISK_GIB = 256

# ---------------------------------------------------------------------------
# Which resources are billed in which state. AN ASSUMPTION, NOT CONFIRMED.
# ---------------------------------------------------------------------------

# For each state, the set of resources that cost money while a runtime is in it.
# - running: all three. These are the three metrics in the billing breakdown.
# - suspended and off (shut down): nothing.
#   Source: Runta's own billing (GET .../billing/usage, read 2026-12-05, docs/api-spike.md)
#   for one runtime (4 vCPU, 1 GiB, 48 GiB) that ran part of the time and was paused the
#   rest. Over the 7-day window it was billed 374.22 vCPU-hours (= 93.6 h at 4 vCPU),
#   93.63 GiB-hours of memory (= 93.6 h at 1 GiB) and 4494.75 GiB-hours of disk (= 93.6 h
#   at 48 GiB): memory and disk were billed for exactly the hours it ran. Dec 4 shows the
#   same (about 17 h each, not 24). Dec 5 (0 while paused) covers only 3 h and billing lags,
#   so it is weak evidence. So a paused runtime seems to cost nothing; we assume suspended
#   and shut-down runtimes behave the same. NOT CONFIRMED by Runta; the UI says so.
# (An earlier version assumed suspended = memory + disk and off = disk; the billing
# data above contradicts that.)
ASSUMED_BILLING = {
    "running": {"vcpu", "memory", "disk"},
    "suspended": set(),
    "off": set(),
}

# Shown on the page next to the estimate.
IDLE_BILLING_SOURCE = "based on Runta's daily billing, Dec 3-5; not confirmed by Runta"


@dataclass(frozen=True)
class DailyCost:
    """Estimated USD per day, split by resource."""

    vcpu_usd: float
    memory_usd: float
    disk_usd: float

    @property
    def total_usd(self) -> float:
        return self.vcpu_usd + self.memory_usd + self.disk_usd


def estimate_cost_per_day(
    vcpus: int,
    memory_mib: int,
    disk_gib: int,
    running_hours: float,
    suspended_hours: float,
) -> DailyCost:
    """Estimated runtime cost for one day. Model (token) fees are NOT included.

    `running_hours` and `suspended_hours` are per day; the rest of the day the
    runtime is assumed to be off.
    """
    if vcpus < 1 or memory_mib < 1:
        raise ValueError("vcpus and memory_mib must be at least 1")
    if not MIN_DISK_GIB <= disk_gib <= MAX_DISK_GIB:
        raise ValueError(f"disk_gib must be {MIN_DISK_GIB} to {MAX_DISK_GIB}")
    if running_hours < 0 or suspended_hours < 0 or running_hours + suspended_hours > HOURS_PER_DAY:
        raise ValueError("running and suspended hours must be 0 or more and add up to at most 24")

    hours_in_state = {
        "running": running_hours,
        "suspended": suspended_hours,
        "off": HOURS_PER_DAY - running_hours - suspended_hours,
    }

    def billed_hours(resource: str) -> float:
        """Hours per day during which this resource costs money."""
        return sum(hours for state, hours in hours_in_state.items() if resource in ASSUMED_BILLING[state])

    return DailyCost(
        vcpu_usd=vcpus * billed_hours("vcpu") * VCPU_HOUR_USD,
        memory_usd=(memory_mib / MIB_PER_GIB) * billed_hours("memory") * MEMORY_GIB_HOUR_USD,
        disk_usd=disk_gib * billed_hours("disk") * DISK_GIB_HOUR_USD,
    )


def days_budget_lasts(budget_usd: float, cost_per_day_usd: float) -> float:
    """How many days a budget lasts at a given daily cost."""
    if budget_usd < 0 or cost_per_day_usd <= 0:
        raise ValueError("budget must be 0 or more and the daily cost above 0")
    return budget_usd / cost_per_day_usd
