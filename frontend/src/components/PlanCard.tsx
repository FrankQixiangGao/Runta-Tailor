// The plan, shown before anything is created in Runta.

import { describeShutdown, describeSuspend, dollars, estimateLabel, overBudgetText, runsLabel } from "../format";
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

  return (
    <section className="card">
      <p className="label">Your plan</p>
      <dl>
        <dt>Task size</dt>
        <dd>{fields.task_size}</dd>
        <dt>Usage</dt>
        <dd>{fields.usage === "always_on" ? "Always on" : "Testing"}</dd>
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
        <dt>Estimated cost</dt>
        <dd>
          ≈ {dollars(estimate.cost_per_month_usd)} / month {estimateLabel(pricesAsOf)}
        </dd>
      </dl>

      {/* Red is used only here and for errors. */}
      {overBudget && <p className="warning">{overBudget}</p>}

      <p className="muted">
        Assumes about {plan.run_minutes} minutes per run. Runtime cost only: model (token) fees are not included.
        The estimate assumes a suspended runtime is billed for memory and disk and a shut-down one for disk only;
        this has not been verified with Runta. In this prototype the suspend and shutdown settings are applied to
        the agent; memory and disk are a recommendation used for the estimate.
      </p>

      <button type="button" disabled={!canLaunch} onClick={onLaunch}>
        Create agent and do a first run
      </button>
      <p className="muted">In live mode each launch creates one new billable agent in your Runta account.</p>
    </section>
  );
}
