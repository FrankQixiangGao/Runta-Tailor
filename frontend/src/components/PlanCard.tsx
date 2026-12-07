// The plan, shown before anything is created in Runta.

import {
  budgetShareText,
  comparisonText,
  describeShutdown,
  describeSuspend,
  dollars,
  estimateLabel,
  lifetimeLabel,
  overBudgetText,
  runsLabel,
  sizeLabel,
} from "../format";
import type { Plan } from "../types";

interface Props {
  plan: Plan;
  pricesAsOf: string;
  /** False once this plan was launched, replaced by a newer one, or while busy. */
  canLaunch: boolean;
  onLaunch: () => void;
}

export function PlanCard({ plan, pricesAsOf, canLaunch, onLaunch }: Props) {
  const { fields, estimate } = plan;
  const overBudget = overBudgetText(estimate);
  const comparison = comparisonText(estimate);
  const budgetShare = budgetShareText(estimate);

  return (
    <section className="card">
      <p className="label">Your plan</p>

      {/* The headline: what leaving the runtime on would cost, next to this plan. */}
      {comparison && (
        <>
          <p className="compare">{comparison}</p>
          <p className="muted">
            Both are estimates for the runtime only, assuming {fields.runs_per_day} run(s) every day: model (token)
            fees are not included.
            {budgetShare && ` This plan would use ${budgetShare}.`}
          </p>
        </>
      )}

      <dl>
        <dt>Task size</dt>
        <dd>{sizeLabel(plan)}</dd>
        <dt>Lifetime</dt>
        <dd>{lifetimeLabel(fields)}</dd>
        <dt>Runs per day</dt>
        <dd>{runsLabel(fields)}</dd>
        <dt>Monthly budget</dt>
        <dd>{estimate.budget_usd === null ? "Not stated" : dollars(estimate.budget_usd)}</dd>
        <dt>Recommended size (estimate)</dt>
        <dd>
          {plan.vcpus} vCPU (fixed by Runta), {plan.memory_mib} MiB memory, {plan.disk_gib} GiB disk
        </dd>
        <dt>Auto-suspend</dt>
        <dd>{describeSuspend(plan.idle_policy)}</dd>
        <dt>Auto-shutdown</dt>
        <dd>{describeShutdown(plan.auto_shutdown_policy)}</dd>
        <dt>Network</dt>
        <dd>Allow only the domains this task needs (recommended; not applied in this prototype)</dd>
        <dt>Estimated cost</dt>
        <dd>
          ≈ {dollars(estimate.cost_per_month_usd)} / month {estimateLabel(pricesAsOf)}
        </dd>
      </dl>

      {/* Red is used only here and for errors. */}
      {overBudget && <p className="warning">{overBudget}</p>}

      <p className="muted">Runtime cost only, model (token) fees not included.</p>
      <details className="muted">
        <summary>How we estimate</summary>
        <p>
          Assumes about {plan.run_minutes} minutes per run. "Always-on" is the same size running 24 hours a day
          with no auto-suspend. The estimate assumes a suspended runtime is billed for memory and disk and a
          shut-down one for disk only; this has not been verified with Runta. In this prototype the suspend and
          shutdown settings are applied to the agent; memory and disk are a recommendation used for the estimate.
        </p>
      </details>

      <button type="button" disabled={!canLaunch} onClick={onLaunch}>
        Create agent and do a first run
      </button>
      <p className="muted">
        In live mode each launch creates one new billable agent in your Runta account. Scheduling is not included
        in this prototype: this does one first run now, and later runs are not scheduled.
      </p>
    </section>
  );
}
