// Turning numbers and policies into the words shown on screen and in the report.
// Pure functions: no React, no network. Tested in format.test.ts.

import type { CostEstimate, IdlePolicy, LaunchResult, Plan, ShutdownPolicy, TaskFields } from "./types";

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
