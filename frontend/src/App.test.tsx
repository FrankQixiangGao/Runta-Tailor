// The conversation logic in App.tsx, tested the way a user meets it: type, press
// Send, look at the page. The backend is replaced by fakes (./api is mocked), so
// each test decides what the "backend" answers and checks what the page sent.

import { cleanup, configure, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { App } from "./App";
import type { LaunchResult, Plan } from "./types";

vi.mock("./api");

// Assistant text is typed out; the part not typed yet is in the page but invisible
// (class "untyped"). Tests must not count it as shown, so text searches skip it.
configure({ defaultIgnore: "script, style, .untyped" });

const plan: Plan = {
  fields: { task_size: "S", usage: "test", budget_usd: 30, runs_per_day: 1, runs_per_day_is_default: true },
  vcpus: 2,
  memory_mib: 1024,
  disk_gib: 32,
  idle_policy: { mode: "suspend_and_wakeup", suspend_after_secs: 240 },
  auto_shutdown_policy: { mode: "enabled", after_seconds: 1920 },
  run_minutes: 2,
  estimate: { cost_per_day_usd: 0.1, cost_per_month_usd: 3, always_on_cost_per_month_usd: 98.41, budget_usd: 30, over_budget: false, days_budget_lasts: 300 },
};

const result: LaunchResult = {
  agent_id: "agent-1",
  applied_idle_policy: plan.idle_policy,
  applied_auto_shutdown_policy: plan.auto_shutdown_policy,
  savings: { tokens_before: 1000, saved_tokens: 150, percent: 15, compressed_requests: 1 },
  savings_read_failed: false,
};

const BUDGET_QUESTION = { question: { field: "budget_usd" as const, text: "What is your monthly budget?" } };
const LAUNCH_BUTTON = { name: "Create agent and do a first run" };

beforeEach(() => {
  // jsdom has no real scrolling; the page only needs the function to exist.
  Element.prototype.scrollIntoView = vi.fn();
  vi.mocked(api.getStatus).mockResolvedValue({
    mock_mode: true,
    provider_ready: true,
    dashboard_url: "https://dashboard.example.test",
    prices_as_of: "2026-12-05",
  });
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

/** Types into the message box and presses Enter, like a user would. */
async function say(text: string) {
  await userEvent.type(await screen.findByLabelText("Message"), `${text}{Enter}`);
}

it("treats the message after a follow-up question as the answer, not a new task", async () => {
  vi.mocked(api.sendChat).mockResolvedValueOnce(BUDGET_QUESTION).mockResolvedValueOnce({ plan });
  render(<App />);

  await say("Summarize my inbox");
  await screen.findByText("What is your monthly budget?");
  await say("about 30");
  await screen.findByText("Your plan");

  expect(api.sendChat).toHaveBeenNthCalledWith(1, "Summarize my inbox", {});
  expect(api.sendChat).toHaveBeenNthCalledWith(2, "Summarize my inbox", { budget_usd: "about 30" });
});

it("shows a greeting for small talk and reads the next message as the task", async () => {
  vi.mocked(api.sendChat).mockResolvedValueOnce({ greeting: "Hi! What should your agent do?" }).mockResolvedValueOnce({ plan });
  render(<App />);

  await say("Hi");
  await screen.findByText("Hi! What should your agent do?");
  await say("Summarize my inbox. Budget $30.");
  await screen.findByText("Your plan");

  expect(api.sendChat).toHaveBeenLastCalledWith("Summarize my inbox. Budget $30.", {});
});

it("does not repeat the greeting when the next message still has no task", async () => {
  vi.mocked(api.sendChat).mockResolvedValue({ greeting: "Hi! What should your agent do?" });
  render(<App />);

  await say("Hi");
  await screen.findByText("Hi! What should your agent do?");
  await say("I want to run my personal project");
  await screen.findByText(/Tell me a bit more/);

  expect(screen.getAllByText("Hi! What should your agent do?")).toHaveLength(1);
});

it("keeps the plan launchable when the next message is only small talk", async () => {
  vi.mocked(api.sendChat).mockResolvedValueOnce({ plan }).mockResolvedValueOnce({ greeting: "Hi!" });
  render(<App />);

  await say("Summarize my inbox. Budget $30.");
  await screen.findByText("Your plan");
  await say("thanks");
  await screen.findByText("Hi!");

  expect(screen.getByRole("button", LAUNCH_BUTTON)).toHaveProperty("disabled", false);
});

it("has an exit link back to the Runta dashboard", async () => {
  render(<App />);

  const exit = await screen.findByRole("link", { name: "Exit to dashboard" });
  expect(exit).toHaveProperty("href", "https://dashboard.example.test/");
});

it("keeps the question open when sending the answer fails", async () => {
  vi.mocked(api.sendChat)
    .mockResolvedValueOnce(BUDGET_QUESTION)
    .mockRejectedValueOnce(new Error("That number is out of range."))
    .mockResolvedValueOnce({ plan });
  render(<App />);

  await say("Summarize my inbox");
  await screen.findByText("What is your monthly budget?");
  await say("5000000");
  await screen.findByText("That number is out of range. Please send your answer again.");
  await say("30");
  await screen.findByText("Your plan");

  // The retry is still an answer to the same question about the same task.
  expect(api.sendChat).toHaveBeenLastCalledWith("Summarize my inbox", { budget_usd: "30" });
});

it("starts over with a new task once a plan has been shown", async () => {
  vi.mocked(api.sendChat).mockResolvedValue({ plan });
  render(<App />);

  await say("Summarize my inbox. Budget $30.");
  await screen.findByText("Your plan");
  await say("Scrape 50 pages instead");

  expect(api.sendChat).toHaveBeenLastCalledWith("Scrape 50 pages instead", {});
});

it("lets a plan be launched only once", async () => {
  vi.mocked(api.sendChat).mockResolvedValue({ plan });
  vi.mocked(api.launch).mockResolvedValue({ plan, result });
  render(<App />);

  await say("Summarize my inbox. Budget $30.");
  const launchButton = await screen.findByRole("button", LAUNCH_BUTTON);
  expect(document.querySelector(".confetti")).toBeNull();
  await userEvent.click(launchButton);
  await screen.findByText("This run used 15.0% fewer tokens");
  // The celebration: confetti appears with the result, not before.
  expect(document.querySelector(".confetti")).not.toBeNull();

  expect(launchButton).toHaveProperty("disabled", true);
  await userEvent.click(launchButton); // a second click does nothing
  expect(api.launch).toHaveBeenCalledTimes(1);
});

it("keeps the Launch button off after a failed launch, and only the newest plan can launch", async () => {
  vi.mocked(api.sendChat).mockResolvedValue({ plan });
  vi.mocked(api.launch).mockRejectedValue(new Error("Setup did not finish."));
  render(<App />);

  await say("Summarize my inbox. Budget $30.");
  await userEvent.click(await screen.findByRole("button", LAUNCH_BUTTON));
  await screen.findByText("Setup did not finish. To try again, describe the task again.");
  expect(document.querySelector(".confetti")).toBeNull(); // nothing to celebrate
  expect(screen.getByRole("button", LAUNCH_BUTTON)).toHaveProperty("disabled", true);

  // Describing the task again gives a second plan; only that one is launchable.
  await say("Summarize my inbox. Budget $30.");
  const buttons = await screen.findAllByRole("button", LAUNCH_BUTTON);
  expect(buttons.map((button) => (button as HTMLButtonElement).disabled)).toEqual([true, false]);
});
