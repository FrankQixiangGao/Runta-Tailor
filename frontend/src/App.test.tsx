// The page around Tailor: a mock dashboard, "+ New runtime" opens Tailor, and
// "Exit to dashboard" comes back. The backend is a fake (./api is mocked).

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { App } from "./App";
import { MockDashboard } from "./components/MockDashboard";
import type { Plan } from "./types";

vi.mock("./api");

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn(); // jsdom has no real scrolling
  vi.mocked(api.getStatus).mockResolvedValue({
    mock_mode: true,
    provider_ready: true,
    dashboard_url: "https://dashboard.example.test",
    prices_as_of: "2026-12-05",
    idle_billing_note: "based on Runta's daily billing, Dec 3-5; not confirmed by Runta",
    greeting: "Hi! I'm Tailor.",
    public_demo: null,
  });
});

afterEach(() => {
  cleanup();
  window.location.hash = ""; // each test starts on the dashboard, as a fresh visit does
  sessionStorage.clear();
  vi.resetAllMocks();
});

it("opens on a clearly labelled mock dashboard, empty like a new account", () => {
  render(<App />);
  screen.getByText(/Mock dashboard \(prototype\)/);
  screen.getByRole("heading", { name: "Runtimes" });
  screen.getByText("No runtimes yet.");
  screen.getByText("Trial · $50 credit"); // a made-up new account
});

it("the empty list also opens Tailor", async () => {
  render(<App />);
  await userEvent.click(screen.getByRole("button", { name: "Let Tailor set up your first one" }));
  await screen.findByText("Hi! I'm Tailor.");
});

it("opens Tailor from + New runtime and comes back with Exit to dashboard", async () => {
  render(<App />);

  await userEvent.click(screen.getByRole("button", { name: "+ New runtime" }));
  await screen.findByText("Hi! I'm Tailor.");

  await userEvent.click(screen.getByRole("button", { name: "Exit to dashboard" }));
  screen.getByRole("heading", { name: "Runtimes" });
});

it("offers Configure manually inside Tailor, as the way around it", async () => {
  render(<App />);
  expect(screen.queryByRole("button", { name: "Configure manually" })).toBeNull(); // one create button only

  await userEvent.click(screen.getByRole("button", { name: "+ New runtime" }));
  await userEvent.click(await screen.findByRole("button", { name: "Configure manually" }));
  screen.getByText(/Manual setup is not part of this prototype/);
});

it("starts Tailor afresh each time it is opened", async () => {
  vi.mocked(api.sendChat).mockResolvedValue({ question: { slot: "budget_usd", text: "What is your budget?" }, state: {} });
  render(<App />);

  await userEvent.click(screen.getByRole("button", { name: "+ New runtime" }));
  await userEvent.type(await screen.findByLabelText("Message"), "Summarize my inbox{Enter}");
  await screen.findByText("What is your budget?");
  await userEvent.click(screen.getByRole("button", { name: "Exit to dashboard" }));

  await userEvent.click(screen.getByRole("button", { name: "+ New runtime" }));
  await screen.findByText("Hi! I'm Tailor.");
  expect(screen.getAllByText("Hi! I'm Tailor.")).toHaveLength(1);
  expect(screen.queryByText("Summarize my inbox")).toBeNull();
});

it("lists a runtime Tailor created, with its estimate and a budget alert that Runta does not enforce", () => {
  const plan: Plan = {
    fields: {
      task_size: "S",
      usage: "shut_down_after_run",
      budget_usd: 10,
      runs_per_day: 2,
      runs_per_day_is_default: false, runs_per_day_confirmed: false, runs_per_day_lowered_from: null,
      task_kind: "reading",
      quick_suspend: false,
      needs_credentials: true,
      target_domains: [],
    },
    vcpus: 2,
    memory_mib: 1024,
    disk_gib: 32,
    idle_policy: { mode: "suspend_and_wakeup", suspend_after_secs: 240 },
    auto_shutdown_policy: { mode: "enabled", after_seconds: 1920 },
    run_minutes: 2,
    estimate: { cost_per_day_usd: 0.12, cost_per_month_usd: 3.58, always_on_cost_per_month_usd: 86.72, budget_usd: 10, over_budget: false, days_budget_lasts: 83 },
  };
  render(<MockDashboard runtimes={[{ agentId: "abcdef1234", plan }]} onNewRuntime={vi.fn()} />);

  screen.getByRole("columnheader", { name: "Est. cost / mo" });
  screen.getByText("≈ $3.58 (estimate)");
  screen.getByText("Shut down after each run");
  screen.getByText("$10.00 (Tailor's warning, not enforced by Runta)");
  expect(screen.queryByText("No runtimes yet.")).toBeNull();
});

it("remembers Tailor in the address, so a reload stays in Tailor", async () => {
  window.location.hash = "";
  render(<App />);
  await userEvent.click(screen.getByRole("button", { name: "+ New runtime" }));
  expect(window.location.hash).toBe("#tailor");

  // A reload: the page starts again from the address.
  cleanup();
  render(<App />);
  expect(await screen.findByText("Set up a runtime that fits your budget.")).toBeTruthy();

  await userEvent.click(screen.getByRole("button", { name: "Exit to dashboard" }));
  expect(window.location.hash).toBe("");
  screen.getByText(/Mock dashboard \(prototype\)/);
});
