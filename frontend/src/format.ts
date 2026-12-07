// Turning numbers and policies into the words shown on screen and in the report.
// Pure functions: no React, no network. Tested in format.test.ts.

import type { CostEstimate, IdlePolicy, LaunchResult, Plan, ShutdownPolicy, TaskFields, Usage } from "./types";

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
/**
 * The lifetimes the user can pick on the plan card. Always-on comes in two kinds,
 * which differ only in how long it waits idle before it suspends.
 */
export const LIFETIMES = [
  { key: "always_on_quick", name: "Always-on, suspend after 4 idle min", usage: "always_on", quickSuspend: true },
  { key: "always_on", name: "Always-on, suspend after 15 idle min", usage: "always_on", quickSuspend: false },
  { key: "shut_down_after_run", name: "Shut down after each run", usage: "shut_down_after_run", quickSuspend: false },
  { key: "test", name: "Trial", usage: "test", quickSuspend: false },
] as const satisfies readonly { key: string; name: string; usage: Usage; quickSuspend: boolean }[];

/** Which of LIFETIMES these fields are. */
export function lifetimeOf(fields: TaskFields) {
  const quick = fields.usage === "always_on" && fields.quick_suspend;
  return LIFETIMES.find((lifetime) => lifetime.usage === fields.usage && lifetime.quickSuspend === quick) ?? LIFETIMES[1];
}

/** "Medium (~10 min per run, assumed)" instead of a bare "M". */
export function sizeLabel(plan: Plan): string {
  return `${SIZE_NAMES[plan.fields.task_size]} (~${plan.run_minutes} min per run, assumed)`;
}

/** What the plan does with the runtime between runs, in plain words. */
export function lifetimeLabel(fields: TaskFields): string {
  switch (fields.usage) {
    case "always_on":
      return `Never shuts down, suspends after ${fields.quick_suspend ? 4 : 15} idle minutes (wake-up not verified)`;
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

/**
 * The saving under the big price: "instead of $98.41 left on 24/7 · 93% less".
 * "Left on 24/7" is the same size with no auto-suspend, what a fresh agent does by
 * default. Null when the plan is not cheaper (a task that runs all day).
 */
export function savingText(estimate: CostEstimate): string | null {
  // A backend started before this field existed does not send it. Without this
  // check the page would crash (blank screen) as soon as a plan arrived.
  if (typeof estimate.always_on_cost_per_month_usd !== "number") return null;
  const leftOn = estimate.always_on_cost_per_month_usd;
  const percentLess = Math.round((1 - estimate.cost_per_month_usd / leftOn) * 100);
  // Not when it saves nothing visible: "93% less" is the point, "0% less" is noise.
  if (estimate.cost_per_month_usd >= leftOn || percentLess < 1) return null;
  return `instead of ${dollars(leftOn)} left on 24/7 · ${percentLess}% less`;
}

/** "fits your $10.00 budget" or "over your $10.00 budget", or null with no budget. */
export function budgetFitText(estimate: CostEstimate): string | null {
  if (estimate.budget_usd === null) return null;
  return `${estimate.over_budget ? "over" : "fits"} your ${dollars(estimate.budget_usd)} budget`;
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
    `2. Monthly cost: about ${dollars(estimate.cost_per_month_usd)} at ${runsLabel(fields)} run(s) per day ${estimateLabel(pricesAsOf)}. Runtime only; model fees not included. Idle time (suspended or shut down) is counted as free: from Runta's daily billing, not confirmed by Runta.`,
    "3. Guardrails:",
    `   - Auto-suspend: ${describeSuspend(result.applied_idle_policy)}. Configured in Runta.`,
    `   - Auto-shutdown: ${describeShutdown(result.applied_auto_shutdown_policy)}. Configured in Runta.`,
    `   - ${budgetCap}`,
  ].join("\n");
}
