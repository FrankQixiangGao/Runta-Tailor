// The result of the first run: what Runta reported, and the cost estimate.

import { useState } from "react";
import { compressedRequests, dollars, estimateLabel, overBudgetText, runsLabel } from "../format";
import type { LaunchResult, Plan, Status } from "../types";

interface Props {
  plan: Plan;
  result: LaunchResult;
  status: Status;
  onShare: () => void;
  /** Back to the dashboard, where the new runtime is listed with its estimate. */
  onBackToDashboard: () => void;
}

export function ResultCard({ plan, result, status, onShare, onBackToDashboard }: Props) {
  const { estimate, fields } = plan;
  const overBudget = overBudgetText(estimate);
  // One report per result is enough, so the button works once.
  const [shared, setShared] = useState(false);

  return (
    <section className="card glow">
      <p className="label">First run</p>

      <SavingsSummary result={result} mockMode={status.mock_mode} />

      <hr />
      <p>
        At {runsLabel(fields)} run(s) per day ≈ {dollars(estimate.cost_per_month_usd)} / month{" "}
        {estimateLabel(status.prices_as_of)}
      </p>
      <p>
        {estimate.budget_usd === null || estimate.days_budget_lasts === null
          ? "No budget stated."
          : `A budget of ${dollars(estimate.budget_usd)} lasts about ${Math.floor(estimate.days_budget_lasts)} days (estimate).`}
      </p>
      {overBudget && <p className="warning">{overBudget}</p>}

      <p className="muted">
        Agent id: {result.agent_id}. It stays in your Runta account, and is billed, until you delete it in the{" "}
        {/* The real dashboard: the one this page opens on is only a mock. */}
        <a href={status.dashboard_url} target="_blank" rel="noopener noreferrer">
          Runta dashboard
        </a>
        .{" "}
        {result.applied_auto_shutdown_policy.mode === "enabled"
          ? "After auto-shutdown it stays off; whether a new run restarts it by itself has not been verified."
          : "Whether a suspended agent wakes up by itself for a new run has not been verified."}
      </p>

      <button
        type="button"
        disabled={shared}
        onClick={() => {
          setShared(true);
          onShare();
        }}
      >
        Share with your manager
      </button>{" "}
      <button type="button" className="secondary" onClick={onBackToDashboard}>
        See it on the dashboard
      </button>
    </section>
  );
}

/** The headline. Green appears only when Runta actually reported a saving. */
function SavingsSummary({ result, mockMode }: { result: LaunchResult; mockMode: boolean }) {
  const { savings } = result;

  if (savings) {
    return (
      <>
        <p className="savings">This run used {savings.percent.toFixed(1)}% fewer tokens</p>
        <p className="muted">Only counts requests Runta compressed (Runta's estimate).</p>
        <p className="muted">
          Reported by Runta: about {savings.saved_tokens.toLocaleString()} of {savings.tokens_before.toLocaleString()}{" "}
          tokens removed from {compressedRequests(savings.compressed_requests)}. The run was a short sample task,
          not your own task.
          {mockMode && " Mock mode: this is a canned number, not this run."}
        </p>
      </>
    );
  }

  if (result.savings_read_failed) {
    // The run worked and the agent is set up; only reading the numbers failed.
    return (
      <>
        <p className="savings neutral">The first run succeeded, but the token savings could not be read from Runta</p>
        <p className="muted">Your agent is set up. Check its token savings in the Runta dashboard.</p>
      </>
    );
  }

  return (
    <>
      <p className="savings neutral">Runta reported no token savings for this run</p>
      <p className="muted">Savings depend on the output of the task (JSON, logs, diffs, search results).</p>
    </>
  );
}
