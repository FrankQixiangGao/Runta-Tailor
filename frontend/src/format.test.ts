// The wording helpers and the manager report. Pure functions, no browser needed.

import { describe, expect, it } from "vitest";
import { buildReport, describeShutdown, describeSuspend, overBudgetText, runsLabel } from "./format";
import type { LaunchResult, Plan } from "./types";

const plan: Plan = {
  fields: { task_size: "M", usage: "test", budget_usd: 40, runs_per_day: 3, runs_per_day_is_default: false },
  vcpus: 2,
  memory_mib: 2048,
  disk_gib: 32,
  idle_policy: { mode: "suspend_and_wakeup", suspend_after_secs: 240 },
  auto_shutdown_policy: { mode: "enabled", after_seconds: 2400 },
  run_minutes: 10,
  estimate: { cost_per_day_usd: 0.22, cost_per_month_usd: 6.53, budget_usd: 40, over_budget: false, days_budget_lasts: 183.7 },
};

const result: LaunchResult = {
  agent_id: "agent-1",
  applied_idle_policy: plan.idle_policy,
  applied_auto_shutdown_policy: plan.auto_shutdown_policy,
  savings: { tokens_before: 33864, saved_tokens: 5005, percent: 14.78, compressed_requests: 1 },
  savings_read_failed: false,
};

describe("wording", () => {
  it("describes policies in minutes and says shutdown is a hard cutoff", () => {
    expect(describeSuspend(plan.idle_policy)).toBe("After 4 idle minutes");
    expect(describeShutdown(plan.auto_shutdown_policy)).toBe("40 minutes after it starts, busy or not");
    expect(describeShutdown({ mode: "disabled" })).toBe("Off");
  });

  it("marks an assumed frequency as assumed", () => {
    expect(runsLabel(plan.fields)).toBe("3");
    expect(runsLabel({ ...plan.fields, runs_per_day: 1, runs_per_day_is_default: true })).toBe("1 (assumed, not stated)");
  });

  it("warns only when over budget", () => {
    expect(overBudgetText(plan.estimate)).toBeNull();
    expect(overBudgetText({ ...plan.estimate, budget_usd: 5, over_budget: true })).toContain("Over budget");
  });
});

describe("buildReport", () => {
  it("has the three items, each labelled for how solid it is", () => {
    const report = buildReport(plan, result, "2026-12-05", false);
    expect(report).toContain("14.8% fewer tokens on the 1 model request Runta compressed");
    expect(report).toContain("about $6.53 at 3 run(s) per day (estimate, prices as of 2026-12-05)");
    expect(report).toContain("Auto-suspend: After 4 idle minutes. Configured in Runta.");
    expect(report).toContain("Runta does not enforce it.");
    expect(report).not.toContain("MOCK DATA");
  });

  it("says so when the numbers are mock data or missing", () => {
    expect(buildReport(plan, result, "2026-12-05", true)).toContain("MOCK DATA, not a real run");
    const noSavings = { ...result, savings: null, savings_read_failed: true };
    expect(buildReport(plan, noSavings, "2026-12-05", false)).toContain("could not be read from Runta");
  });
});
