// A MOCK of the Runta dashboard's Runtimes page, as a brand-new user sees it, so
// Tailor has a home: behind "+ New runtime" and the empty list. Only a shell:
// nothing here is real except the runtimes Tailor created in this session, the
// menu does nothing, and the account is made up.

import type { ReactNode } from "react";
import { dollars, lifetimeOf } from "../format";
import type { CreatedRuntime } from "../types";

// The name Tailor gives every agent it creates (backend/runta/flow.py, AGENT_NAME).
const AGENT_NAME = "runta-tailor";

/** Small line icons, drawn here (not Runta's own artwork). */
function Icon({ children }: { children: ReactNode }) {
  return (
    <svg className="dash-icon" viewBox="0 0 16 16" aria-hidden="true">
      {children}
    </svg>
  );
}

const ICONS: Record<string, ReactNode> = {
  Runtimes: (
    <Icon>
      <rect x="2" y="2.5" width="12" height="4.5" rx="1" />
      <rect x="2" y="9" width="12" height="4.5" rx="1" />
    </Icon>
  ),
  Checkpoints: (
    <Icon>
      <path d="M8 2 14 5 8 8 2 5Z" />
      <path d="M2 8.5 8 11.5 14 8.5" />
      <path d="M2 11.5 8 14.5 14 11.5" />
    </Icon>
  ),
  Secrets: (
    <Icon>
      <path d="M8 1.5 13.5 3.5V8c0 3-2.5 5.3-5.5 6.5C5 13.3 2.5 11 2.5 8V3.5Z" />
    </Icon>
  ),
  "Cost & Usage": (
    <Icon>
      <path d="M3.5 13.5V9M8 13.5V3M12.5 13.5V6.5" />
    </Icon>
  ),
  Settings: (
    <Icon>
      <circle cx="8" cy="8" r="2.5" />
      <path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4" />
    </Icon>
  ),
};

// The menu. Only "Runtimes" is this page; the rest do nothing.
const MENU = ["Runtimes", "Checkpoints", "Secrets", "Cost & Usage", "Settings"];

/**
 * The four usage cards. A new account shows zeros. Each runtime Tailor created adds
 * its disk, and, while it suspends instead of shutting down, its memory (its CPU
 * is counted only while running, which it is not between runs).
 */
function usageStats(runtimes: CreatedRuntime[]) {
  const suspended = runtimes.filter((runtime) => runtime.plan.fields.usage === "always_on");
  const memoryGib = suspended.reduce((sum, runtime) => sum + runtime.plan.memory_mib / 1024, 0);
  const diskGib = runtimes.reduce((sum, runtime) => sum + runtime.plan.disk_gib, 0);
  return [
    { label: "Runtimes", value: String(runtimes.length), unit: "", note: runtimes.length ? "Created with Tailor" : "None yet" },
    { label: "vCPU", value: "0", unit: "vCPU", note: "Running runtimes" },
    { label: "Memory", value: String(Number(memoryGib.toFixed(1))), unit: "GiB", note: "Running and paused runtimes" },
    { label: "Disk", value: String(diskGib), unit: "GiB", note: "All retained runtime disks" },
  ];
}

interface Props {
  /** Runtimes created with Tailor in this session. */
  runtimes: CreatedRuntime[];
  /** "+ New runtime", or the empty list's link: opens Tailor. */
  onNewRuntime: () => void;
}

export function MockDashboard({ runtimes, onNewRuntime }: Props) {
  return (
    <div className="dashboard">
      <aside className="dash-sidebar" aria-label="Dashboard menu (mock)">
        <span className="wordmark">RUNTA</span>
        <ul className="dash-nav">
          {MENU.map((item) => (
            <li key={item} className={item === "Runtimes" ? "active" : "inert"} aria-current={item === "Runtimes" ? "page" : undefined}>
              {ICONS[item]}
              {item}
              {item !== "Runtimes" && <span className="visually-hidden"> (not in this mock)</span>}
            </li>
          ))}
        </ul>
        {/* A made-up new account, so the demo starts where onboarding starts. */}
        <div className="dash-account">
          <strong>Your Org</strong>
          <span>Trial · $50 credit</span>
        </div>
      </aside>

      <main className="dash-main">
        <p className="dash-mock-label">Mock dashboard (prototype): a stand-in, not the real Runta dashboard</p>

        <div className="dash-header">
          <div>
            <h1>Runtimes</h1>
            <p>Where your agents run.</p>
          </div>
          <button type="button" className="square dash-new" onClick={onNewRuntime}>
            + New runtime
          </button>
        </div>

        <ul className="dash-stats" aria-label="Usage">
          {usageStats(runtimes).map((stat) => (
            <li key={stat.label} className="dash-stat">
              <p className="dash-stat-label">{stat.label}</p>
              <p className="dash-stat-value">
                {stat.value}
                {stat.unit && <span> {stat.unit}</span>}
              </p>
              <p className="dash-stat-note">{stat.note}</p>
            </li>
          ))}
        </ul>

        {runtimes.length === 0 ? (
          // A new user has no runtimes: the empty list is the way into Tailor.
          <section className="dash-empty">
            <p>No runtimes yet.</p>
            <button type="button" className="link" onClick={onNewRuntime}>
              Let Tailor set up your first one <span aria-hidden="true">→</span>
            </button>
          </section>
        ) : (
          // The end of the story: Tailor's estimate stays next to the runtime.
          // Scrolls sideways on its own on a narrow screen, so the page itself never does.
          <div className="dash-table-wrap">
            <table className="dash-table">
              <caption className="visually-hidden">Runtimes created with Tailor in this session</caption>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Lifetime</th>
                  <th scope="col">Est. cost / mo</th>
                  <th scope="col">Budget alert</th>
                </tr>
              </thead>
              <tbody>
                {/* The index too: in mock mode every agent has the same made-up id. */}
                {runtimes.map(({ agentId, plan }, index) => (
                  <tr key={`${index}-${agentId}`}>
                    <td>
                      {AGENT_NAME} <span className="muted">{agentId.slice(0, 8)}</span>
                    </td>
                    <td>{lifetimeOf(plan.fields).name}</td>
                    <td>≈ {dollars(plan.estimate.cost_per_month_usd)} (estimate)</td>
                    <td>
                      {plan.fields.budget_usd === null
                        ? "None"
                        : `${dollars(plan.fields.budget_usd)} (Tailor's warning, not enforced by Runta)`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </main>
    </div>
  );
}
