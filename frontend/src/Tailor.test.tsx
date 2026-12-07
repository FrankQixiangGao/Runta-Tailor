// The conversation logic in Tailor.tsx, tested the way a user meets it: type, press
// Send, look at the page. The backend is replaced by fakes (./api is mocked), so
// each test decides what the "backend" answers and checks what the page sent.

import { cleanup, configure, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { Tailor } from "./Tailor";
import type { LaunchResult, Plan, Suggestion } from "./types";

vi.mock("./api");

// Assistant text is typed out; the part not typed yet is in the page but invisible
// (class "untyped"). Tests must not count it as shown, so text searches skip it.
configure({ defaultIgnore: "script, style, .untyped" });

const plan: Plan = {
  fields: { task_size: "S", usage: "test", budget_usd: 30, runs_per_day: 1, runs_per_day_is_default: true, task_kind: "other", needs_state: false, needs_state_is_assumed: false, quick_suspend: false, needs_credentials: false, target_domains: [] },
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

// Tailor's suggestion for an always-on version of `plan`: suspend after 4 idle minutes.
const alwaysOnPlan: Plan = {
  ...plan,
  fields: { ...plan.fields, usage: "always_on" },
  estimate: { ...plan.estimate, cost_per_month_usd: 15.01 },
};
const suggestedPlan: Plan = { ...plan, fields: { ...plan.fields, usage: "always_on", quick_suspend: true } };
const SUGGESTION: Suggestion = {
  change: {
    topic: "suspend",
    title: "Suspend after 4 idle minutes",
    why: "Your task runs about 2 min a day; the other 23 h 58 min it would sit idle.",
    details: "Assumes Runta still bills an idle runtime.",
    applied: true,
  },
  plan: suggestedPlan,
};
const SECOND_SUGGESTION: Suggestion = {
  change: { topic: "runs", title: "1 run a day", why: "If your sources update once a day, 1 run is enough.", details: "", applied: true },
  plan: { ...suggestedPlan, fields: { ...suggestedPlan.fields, runs_per_day: 1 } },
};

const INTRO = "Hi! I'm Tailor. What should your agent do?";
// Backend replies. `state` is opaque to the page: it only sends it back.
const BUDGET_QUESTION = { question: { slot: "budget_usd", text: "What is your monthly budget?" }, state: { asked: 1 } };
const TASK_QUESTION = { question: { slot: "task", text: "What should the agent actually do?" }, state: { asked: 1 } };
const PLAN_REPLY = { text: "Here is a setup that fits.", plan, suggestion: null, state: {} };
const LAUNCH_BUTTON = { name: "Create agent and do a first run" };

beforeEach(() => {
  // jsdom has no real scrolling; the page only needs the function to exist.
  Element.prototype.scrollIntoView = vi.fn();
  vi.mocked(api.getStatus).mockResolvedValue({
    mock_mode: true,
    provider_ready: true,
    dashboard_url: "https://dashboard.example.test",
    prices_as_of: "2026-12-05",
    idle_billing_note: "based on Runta's daily billing, Dec 3-5; not confirmed by Runta",
    greeting: INTRO,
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

it("sends back the state from the last reply with each message", async () => {
  vi.mocked(api.sendChat).mockResolvedValueOnce(BUDGET_QUESTION).mockResolvedValueOnce(PLAN_REPLY);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox");
  await screen.findByText("What is your monthly budget?");
  await say("about 30");
  await screen.findByText("Your plan");

  expect(api.sendChat).toHaveBeenNthCalledWith(1, "Summarize my inbox", {});
  expect(api.sendChat).toHaveBeenNthCalledWith(2, "about 30", { asked: 1 });
});

it("introduces itself before the user types, and an example task starts the flow in one click", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await screen.findByText(INTRO);
  await userEvent.click(screen.getByRole("button", { name: "Small scraping script" }));

  await screen.findByText("Your plan");
  expect(api.sendChat).toHaveBeenCalledWith("Run a small scraping script 3 times a day, budget $40", {});
  // The examples are gone once the user has said something.
  expect(screen.queryByRole("button", { name: "Small scraping script" })).toBeNull();
});

it("does not repeat the introduction, and shows the examples again when asked for the task", async () => {
  vi.mocked(api.sendChat).mockResolvedValueOnce(TASK_QUESTION);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await screen.findByText(INTRO);
  await say("Hi");
  await screen.findByText("What should the agent actually do?");
  expect(screen.getAllByText(INTRO)).toHaveLength(1);
  screen.getByRole("button", { name: "Small scraping script" }); // one click away
});

it("keeps an earlier plan launchable until a new plan replaces it", async () => {
  vi.mocked(api.sendChat).mockResolvedValueOnce(PLAN_REPLY).mockResolvedValueOnce(TASK_QUESTION);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await screen.findByText("Your plan");
  await say("thanks");
  await screen.findByText("What should the agent actually do?");

  expect(screen.getByRole("button", LAUNCH_BUTTON)).toHaveProperty("disabled", false);
});

it("has an Exit button back to the dashboard", async () => {
  const onExit = vi.fn();
  render(<Tailor onExit={onExit} onCreated={vi.fn()} />);

  await userEvent.click(await screen.findByRole("button", { name: "Exit to dashboard" }));
  expect(onExit).toHaveBeenCalledTimes(1);
});

it("keeps what the chat knew when sending a message fails", async () => {
  vi.mocked(api.sendChat)
    .mockResolvedValueOnce(BUDGET_QUESTION)
    .mockRejectedValueOnce(new Error("That number is out of range."))
    .mockResolvedValueOnce(PLAN_REPLY);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox");
  await screen.findByText("What is your monthly budget?");
  await say("5000000");
  await screen.findByText("That number is out of range. Please send it again.");
  await say("30");
  await screen.findByText("Your plan");

  // The retry goes with the same state as the failed message.
  expect(api.sendChat).toHaveBeenLastCalledWith("30", { asked: 1 });
});

it("starts over with a new task once a plan has been shown", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await screen.findByText("Your plan");
  await say("Scrape 50 pages instead");

  // A plan ends the conversation (its reply carries an empty state): this is a new one.
  expect(api.sendChat).toHaveBeenLastCalledWith("Scrape 50 pages instead", {});
});

it("lets a plan be launched only once", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.launch).mockResolvedValue({ plan, result });
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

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
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.launch).mockRejectedValue(new Error("Setup did not finish."));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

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

it("fits one suggestion at a time: Accept, then the next, then Fitted and Create", async () => {
  vi.mocked(api.sendChat).mockResolvedValue({ ...PLAN_REPLY, plan: alwaysOnPlan, suggestion: SUGGESTION });
  vi.mocked(api.getPlan)
    .mockResolvedValueOnce({ plan: suggestedPlan, suggestion: SECOND_SUGGESTION })
    .mockResolvedValueOnce({ plan: suggestedPlan, suggestion: null });
  vi.mocked(api.launch).mockResolvedValue({ plan: suggestedPlan, result });
  const onCreated = vi.fn();
  render(<Tailor onExit={vi.fn()} onCreated={onCreated} />);

  await say("Summarize my inbox. Budget $30.");
  // The top of the card: the cost, labelled as an estimate of the runtime only.
  await screen.findByText(/≈ \$15\.01 \/ month/);
  screen.getByText("estimate · runtime only");
  // The assumption the price rests on most is said next to it, with its source.
  screen.getByText(/Idle time \(suspended or shut down\) counted as free: based on Runta's daily billing/);
  // One suggestion, with its price and one reason. No Create button until fitted.
  screen.getByText("Suspend after 4 idle minutes → ≈ $3.00 / month");
  expect(screen.queryByRole("button", LAUNCH_BUTTON)).toBeNull();

  await userEvent.click(screen.getByRole("button", { name: "Accept" }));
  expect(api.getPlan).toHaveBeenLastCalledWith(suggestedPlan.fields, ["suspend"]);
  await screen.findByText("1 run a day → ≈ $3.00 / month"); // the next one, only now

  await userEvent.click(screen.getByRole("button", { name: "Keep mine" }));
  // Keep mine: the settings stay, the topic is closed.
  expect(api.getPlan).toHaveBeenLastCalledWith(suggestedPlan.fields, ["suspend", "runs"]);
  await screen.findByText(/1 change accepted/);

  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  expect(api.launch).toHaveBeenCalledWith(suggestedPlan.fields);
  await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ agentId: "agent-1", plan: suggestedPlan }));
});

it("is fitted at once when no suggestion applies", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await screen.findByText(/No changes accepted/);
  expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  screen.getByRole("button", LAUNCH_BUTTON);
});

it("recomputes the plan when the user changes a setting, and launches the new one", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  const twiceADay = { ...plan, fields: { ...plan.fields, runs_per_day: 2, runs_per_day_is_default: false } };
  vi.mocked(api.getPlan).mockResolvedValue({ plan: twiceADay, suggestion: null });
  vi.mocked(api.launch).mockResolvedValue({ plan: twiceADay, result });
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  const runs = await screen.findByLabelText("Runs per day");
  const scrollsBefore = vi.mocked(Element.prototype.scrollIntoView).mock.calls.length;
  await userEvent.clear(runs); // an empty box is not a valid value: nothing is sent
  expect(api.getPlan).not.toHaveBeenCalled();
  // ...and Launch waits, because it would send a value the box no longer shows.
  expect(screen.getByRole("button", LAUNCH_BUTTON)).toHaveProperty("disabled", true);
  await userEvent.type(runs, "2");
  expect(api.getPlan).toHaveBeenLastCalledWith(twiceADay.fields, []);
  await screen.findByText(/^2 runs a day/); // the card follows the edit
  // Editing the card does not move the page.
  expect(vi.mocked(Element.prototype.scrollIntoView).mock.calls.length).toBe(scrollsBefore);

  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  expect(api.launch).toHaveBeenCalledWith(twiceADay.fields);
});

it("keeps every change when the user changes a second setting before the first is recomputed", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.getPlan).mockReturnValue(new Promise(() => {})); // the backend never answers
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  const runs = await screen.findByLabelText("Runs per day");
  await userEvent.clear(runs);
  await userEvent.type(runs, "5");
  await userEvent.selectOptions(screen.getByLabelText("Task size"), "M");

  expect(api.getPlan).toHaveBeenLastCalledWith(
    { ...plan.fields, runs_per_day: 5, runs_per_day_is_default: false, task_size: "M" },
    [],
  );
  // Nothing launches until the newest plan is back.
  expect(screen.getByRole("button", LAUNCH_BUTTON)).toHaveProperty("disabled", true);
});

it("scrolls a new plan card's top into view, where the price is", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await screen.findByText("Your plan");
  const scrolled = vi.mocked(Element.prototype.scrollIntoView).mock;
  const lastTarget = scrolled.contexts[scrolled.contexts.length - 1] as Element;
  expect(lastTarget.classList.contains("card")).toBe(true);
  expect(scrolled.calls.at(-1)?.[0]).toMatchObject({ block: "start" });
});
