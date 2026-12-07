// Turning numbers and policies into the words shown on screen and in the report.
// Pure functions: no React, no network. Tested in format.test.ts.

import type { Change, CostEstimate, IdlePolicy, LaunchResult, Plan, ShutdownPolicy, TaskFields, Usage } from "./types";

export function dollars(amount: number): string {
  return "$" + amount.toFixed(2);
}

export function describeSuspend(policy: IdlePolicy): string {
  if (!("suspend_after_secs" in policy)) return "Off";
  return `After ${Math.round(policy.suspend_after_secs / 60)} idle minutes`;
}

export function describeShutdown(policy: ShutdownPolicy): string {
  if (policy.mode === "disabled") return "Off";
  // A hard cutoff counted from when the runtime starts, not an idle timer.
  return `${Math.round(policy.after_seconds / 60)} minutes after it starts, busy or not`;
}

export const SIZE_NAMES = { S: "Small", M: "Medium", L: "Large" };

/** The name of each lifetime, as shown in the Lifetime menu. */
export const USAGE_NAMES: Record<Usage, string> = {
  always_on: "Always-on",
  shut_down_after_run: "Shut down after each run",
  test: "Trial",
};

/** "Medium (~10 min per run, assumed)" instead of a bare "M". */
export function sizeLabel(plan: Plan): string {
  return `${SIZE_NAMES[plan.fields.task_size]} (~${plan.run_minutes} min per run, assumed)`;
}

/** What the plan does with the runtime between runs, in plain words. */
export function lifetimeLabel(fields: TaskFields): string {
  switch (fields.usage) {
    case "always_on":
      return "Never shuts down, suspends when idle (wake-up not verified)";
    case "shut_down_after_run":
      return "Suspends when idle, then shuts down; assumed to start again for the next run (not verified)";
    case "test":
      return "For trying it out: the same settings as Shut down after each run";
  }
}

/** "1 run a day", "3 runs a day", "0.14 runs a day". */
export function runsPerDayText(runs: number): string {
  const count = Number.isInteger(runs) ? String(runs) : runs.toFixed(2);
  return `${count} run${runs === 1 ? "" : "s"} a day`;
}

/** The "You asked for" side of Tailor's suggestion: "always-on, 3 runs a day". */
export function askedForText(fields: TaskFields): string {
  return `${USAGE_NAMES[fields.usage].toLowerCase()}, ${runsPerDayText(fields.runs_per_day)}`;
}

/** The "Tailor suggests" side: the applied changes, e.g. "shut down after each run, 1 run a day". */
export function suggestedText(changes: Change[]): string {
  return changes
    .filter((change) => change.applied)
    .map((change) => change.title.charAt(0).toLowerCase() + change.title.slice(1))
    .join(", ");
}

/**
 * "With no auto-suspend, the same size would cost ≈ $98.41 / month.", or null when
 * that is not more than the plan (a task that runs all day cannot be suspended).
 * It does not depend on runs per day: with no auto-suspend the runtime is on all day.
 */
export function noSuspendText(estimate: CostEstimate): string | null {
  // A backend started before this field existed does not send it. Without this
  // check the page would crash (blank screen) as soon as a plan arrived.
  if (typeof estimate.always_on_cost_per_month_usd !== "number") return null;
  const noSuspend = dollars(estimate.always_on_cost_per_month_usd);
  // Also null when they differ by less than a cent: "$98.41 vs $98.41" says nothing.
  if (estimate.cost_per_month_usd >= estimate.always_on_cost_per_month_usd || noSuspend === dollars(estimate.cost_per_month_usd)) {
    return null;
  }
  return `With no auto-suspend, the same size would cost ≈ ${noSuspend} / month, however often it runs.`;
}

/** "about 16% of your $40.00 budget", or null with no budget or when over it (the warning says that). */
export function budgetShareText(estimate: CostEstimate): string | null {
  if (estimate.budget_usd === null || estimate.budget_usd <= 0 || estimate.over_budget) return null;
  const percent = Math.round((estimate.cost_per_month_usd / estimate.budget_usd) * 100);
  // Never print "0%": a tiny share is shown as "less than 1%".
  const share = percent < 1 ? "less than 1%" : `about ${percent}%`;
  return `${share} of your ${dollars(estimate.budget_usd)} budget`;
}

/** Be clear when the frequency was our assumption, not something the user said. */
export function runsLabel(fields: TaskFields): string {
  return fields.runs_per_day_is_default ? `${fields.runs_per_day} (assumed, not stated)` : String(fields.runs_per_day);
}

export function estimateLabel(pricesAsOf: string): string {
  return `(estimate, prices as of ${pricesAsOf})`;
}

/** The red over-budget warning, or null when there is nothing to warn about. */
export function overBudgetText(estimate: CostEstimate): string | null {
  if (!estimate.over_budget || estimate.budget_usd === null) return null;
  return `Over budget: about ${dollars(estimate.cost_per_month_usd)} a month against a budget of ${dollars(estimate.budget_usd)}.`;
}

export function compressedRequests(count: number): string {
  return `the ${count} model request${count === 1 ? "" : "s"} Runta compressed`;
}

/**
 * The short plain-text report for a manager. Three items, each labelled for how
 * solid it is: reported by Runta, estimated by this tool, or really configured.
 */
export function buildReport(plan: Plan, result: LaunchResult, pricesAsOf: string, mockMode: boolean): string {
  const { estimate, fields } = plan;

  let savings = "Runta reported no token savings on the first run";
  if (result.savings_read_failed) {
    savings = "The first run succeeded, but its token savings could not be read from Runta";
  }
  if (result.savings) {
    savings =
      `${result.savings.percent.toFixed(1)}% fewer tokens on ${compressedRequests(result.savings.compressed_requests)} in the first run ` +
      "(reported by Runta from its own token estimates, on a sample task" +
      (mockMode ? "; MOCK DATA, not a real run)" : ")");
  }

  let budgetCap = "No budget cap was set.";
  if (estimate.budget_usd !== null) {
    budgetCap =
      `Budget cap of ${dollars(estimate.budget_usd)} / month: a warning from this setup tool only. Runta does not enforce it.` +
      (estimate.over_budget ? " The estimate is currently OVER this budget." : "");
  }

  return [
    "Runta Tailor: agent setup summary",
    "",
    `1. Token savings: ${savings}.`,
    `2. Monthly cost: about ${dollars(estimate.cost_per_month_usd)} at ${runsLabel(fields)} run(s) per day ${estimateLabel(pricesAsOf)}. Runtime only; model fees not included. Billing while suspended or shut down is assumed, not verified.`,
    "3. Guardrails:",
    `   - Auto-suspend: ${describeSuspend(result.applied_idle_policy)}. Configured in Runta.`,
    `   - Auto-shutdown: ${describeShutdown(result.applied_auto_shutdown_policy)}. Configured in Runta.`,
    `   - ${budgetCap}`,
  ].join("\n");
}
