// The conversation logic in Tailor.tsx, tested the way a user meets it: type, press
// Send, look at the page. The backend is replaced by fakes (./api is mocked), so
// each test decides what the "backend" answers and checks what the page sent.

import { StrictMode } from "react";
import { cleanup, configure, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as api from "./api";
import { Tailor } from "./Tailor";
import { polling } from "./launches";
import type { Launch, LaunchResult, Plan, PublicDemoStatus, Status, Suggestion } from "./types";

// Every function is replaced by a fake; the error class stays real, so the page can
// tell a refused request (with its status) from any other failure.
vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  const fakes: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(actual)) {
    fakes[name] = typeof value === "function" ? vi.fn() : value;
  }
  // A class is also a "function", so put the real error class back: the page checks `instanceof ApiRequestError`.
  return { ...fakes, ApiRequestError: actual.ApiRequestError };
});

// Assistant text is typed out; the part not typed yet is in the page but invisible
// (class "untyped"). Tests must not count it as shown, so text searches skip it.
configure({ defaultIgnore: "script, style, .untyped" });

const plan: Plan = {
  fields: { task_size: "S", usage: "test", budget_usd: 30, runs_per_day: 1, runs_per_day_is_default: true, runs_per_day_confirmed: false, runs_per_day_lowered_from: null, task_kind: "other", quick_suspend: false, needs_credentials: false, target_domains: [] },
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
  answer: null,
};

/** A launch as GET /v1/launches/{id} returns it: succeeded, unless `changes` say otherwise. */
function launchOf(launchedPlan: Plan, changes: Partial<Launch> = {}): Launch {
  return {
    id: "launch-1",
    status: "succeeded",
    step: null,
    plan: launchedPlan,
    result,
    error: null,
    agent_id: result.agent_id,
    deletes_at: null,
    repo: null,
    updated_at: new Date().toISOString(),
    ...changes,
  };
}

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
const LAUNCH_BUTTON = { name: "Create runtime and do a first run" };

/** Presses "Create agent" in the pop-up that Create opens, with what was typed there. */
async function confirmLaunch() {
  await userEvent.click(await screen.findByRole("button", { name: "Create runtime" }));
}

/** What a local backend (mock mode) answers to /v1/status. */
const LOCAL_STATUS: Status = {
  mock_mode: true,
  provider_ready: true,
  dashboard_url: "https://dashboard.example.test",
  prices_as_of: "2026-12-05",
  idle_billing_note: "based on Runta's daily billing, Dec 3-5; not confirmed by Runta",
  greeting: INTRO,
  public_demo: null,
};

beforeEach(() => {
  // jsdom has no real scrolling; the page only needs the function to exist.
  Element.prototype.scrollIntoView = vi.fn();
  vi.mocked(api.getStatus).mockResolvedValue(LOCAL_STATUS);
  polling.intervalMs = 0; // follow a launch without real waits
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear(); // the saved conversation (savedChat.ts)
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
  expect(screen.getAllByText(INTRO)).toHaveLength(1); // brought back at once, not typed again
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
  vi.mocked(api.startLaunch).mockResolvedValue(launchOf(plan));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  const launchButton = await screen.findByRole("button", LAUNCH_BUTTON);
  expect(document.querySelector(".confetti")).toBeNull();
  await userEvent.click(launchButton);
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
  await screen.findByText("This run used 15.0% fewer tokens");
  // The celebration: confetti appears with the result, not before.
  expect(document.querySelector(".confetti")).not.toBeNull();

  expect(launchButton).toHaveProperty("disabled", true);
  await userEvent.click(launchButton); // a second click does nothing
  expect(api.startLaunch).toHaveBeenCalledTimes(1);
});

it("keeps the Launch button off after a failed launch, and only the newest plan can launch", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.startLaunch).mockResolvedValue(launchOf(plan, { status: "running", result: null }));
  vi.mocked(api.getLaunch).mockResolvedValue(
    launchOf(plan, { status: "failed", result: null, error: { code: "runta_unavailable", message: "Setup did not finish.", retryable: true } }),
  );
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await userEvent.click(await screen.findByRole("button", LAUNCH_BUTTON));
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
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
  vi.mocked(api.startLaunch).mockResolvedValue(launchOf(suggestedPlan));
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
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
  // A fresh Idempotency-Key, and no access code: not the public demo.
  expect(api.startLaunch).toHaveBeenCalledWith(suggestedPlan.fields, expect.any(String), undefined, undefined);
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
  vi.mocked(api.startLaunch).mockResolvedValue(launchOf(twiceADay));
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
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
  expect(api.startLaunch).toHaveBeenCalledWith(twiceADay.fields, expect.any(String), undefined, undefined);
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
    { ...plan.fields, runs_per_day: 5, runs_per_day_is_default: false, runs_per_day_confirmed: false, runs_per_day_lowered_from: null, task_size: "M" },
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

// ----- The public demo (Vercel + Cloud Run) -----

const PUBLIC_DEMO: PublicDemoStatus = { launch_enabled: true, launches_left: 3, delete_after_minutes: 30, shutdown_after_minutes: 25 };

/** A refused request, as api.ts throws it. */
function refused(code: string, message: string, status: number): Error {
  return new api.ApiRequestError({ code, message, retryable: false }, status);
}

/** Opens Tailor as the public demo, and gets a plan card on the page. */
async function publicDemoWithPlan(publicDemo = PUBLIC_DEMO) {
  vi.mocked(api.getStatus).mockResolvedValue({ ...LOCAL_STATUS, mock_mode: false, public_demo: publicDemo });
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);
  await say("Summarize my inbox. Budget $30.");
  await screen.findByText("Your plan");
}

it("on the public demo, Create needs the access code and sends it", async () => {
  vi.mocked(api.startLaunch).mockResolvedValue(launchOf(plan, { deletes_at: "2026-12-07T12:30:00Z" }));
  await publicDemoWithPlan();

  expect(screen.getByText(/shuts down 25 minutes after it is created/)).toBeTruthy();
  // No code box on the card: Create opens a pop-up that asks for it.
  expect(screen.queryByLabelText("Access code")).toBeNull();
  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  const dialog = screen.getByRole("dialog");
  expect(screen.getByRole("button", { name: "Create runtime" })).toHaveProperty("disabled", true);
  await userEvent.type(screen.getByLabelText("Access code"), "open-sesame{Enter}");

  expect(dialog.isConnected).toBe(false); // the pop-up closed
  expect(api.startLaunch).toHaveBeenCalledWith(plan.fields, expect.any(String), "open-sesame", undefined);
  // The result says when the agent goes away.
  expect(await screen.findByText(/Demo runtime agent-1 will be deleted automatically at/)).toBeTruthy();
});

it("on the public demo, a wrong access code can be corrected without starting over", async () => {
  vi.mocked(api.startLaunch)
    .mockRejectedValueOnce(refused("access_code_invalid", "That access code is not right.", 401))
    .mockResolvedValueOnce(launchOf(plan, { deletes_at: "2026-12-07T12:30:00Z" }));
  await publicDemoWithPlan();

  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  await userEvent.type(screen.getByLabelText("Access code"), "wrong");
  await userEvent.click(screen.getByRole("button", { name: "Create runtime" }));
  await screen.findByText("That access code is not right.");

  // Nothing was created, so the same plan can still be launched.
  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  await userEvent.type(screen.getByLabelText("Access code"), "open-sesame{Enter}");
  expect(api.startLaunch).toHaveBeenLastCalledWith(plan.fields, expect.any(String), "open-sesame", undefined);
});

it("on the public demo, Cancel or Escape closes the pop-up without creating anything", async () => {
  await publicDemoWithPlan();

  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();

  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(api.startLaunch).not.toHaveBeenCalled();
});

it("on the public demo, Create is off when the demo is out of launches", async () => {
  await publicDemoWithPlan({ ...PUBLIC_DEMO, launches_left: 0 });

  expect(screen.getByRole("button", LAUNCH_BUTTON)).toHaveProperty("disabled", true);
  expect(screen.getByText(/as many runtimes as it may for now/)).toBeTruthy();
});

// ----- Following a launch in the background -----

it("shows each step of a running launch, then the result", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.startLaunch).mockResolvedValue(launchOf(plan, { status: "running", step: null, result: null }));
  let finish = () => {};
  vi.mocked(api.getLaunch)
    .mockResolvedValueOnce(launchOf(plan, { status: "running", step: "first_run", result: null }))
    .mockReturnValueOnce(new Promise((resolve) => (finish = () => resolve(launchOf(plan)))));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await userEvent.click(await screen.findByRole("button", LAUNCH_BUTTON));
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
  await screen.findByText("Step 4 of 5: Doing one sample run…");
  // While it runs, the launch is remembered, so a reload can pick it up.
  expect(localStorage.getItem("tailor.runningLaunch")).toBe("launch-1");

  finish();
  await screen.findByText("This run used 15.0% fewer tokens");
  expect(localStorage.getItem("tailor.runningLaunch")).toBeNull();
});

it("after a reload, picks up the launch that was running and shows its result", async () => {
  localStorage.setItem("tailor.runningLaunch", "launch-1");
  vi.mocked(api.getLaunch).mockResolvedValue(launchOf(plan));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await screen.findByText("This run used 15.0% fewer tokens");
  expect(api.getLaunch).toHaveBeenCalledWith("launch-1");
  expect(api.startLaunch).not.toHaveBeenCalled();
});

it("asks again with the same key when the answer to Create is lost, so no second agent is made", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.startLaunch)
    .mockRejectedValueOnce(new TypeError("Failed to fetch")) // the network blinked
    .mockResolvedValueOnce(launchOf(plan));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await userEvent.click(await screen.findByRole("button", LAUNCH_BUTTON));
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
  await screen.findByText("This run used 15.0% fewer tokens");

  const keys = vi.mocked(api.startLaunch).mock.calls.map((call) => call[1]);
  expect(keys).toHaveLength(2);
  expect(keys[1]).toBe(keys[0]);
});

it("after a refused Create, the same plan keeps its key and the status is read again", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.startLaunch)
    .mockRejectedValueOnce(new api.ApiRequestError({ code: "rate_limited", message: "Too many requests.", retryable: true }, 429))
    .mockResolvedValueOnce(launchOf(plan));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await userEvent.click(await screen.findByRole("button", LAUNCH_BUTTON));
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
  await screen.findByText("Too many requests.");
  expect(api.startLaunch).toHaveBeenCalledTimes(1); // a clear refusal is not retried by itself
  await waitFor(() => expect(api.getStatus).toHaveBeenCalledTimes(2));

  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  await confirmLaunch(); // the pop-up after Create: no repo, so the sample task
  const keys = vi.mocked(api.startLaunch).mock.calls.map((call) => call[1]);
  expect(keys[1]).toBe(keys[0]);
});

it("after a reload, a blinking network does not lose the running launch", async () => {
  localStorage.setItem("tailor.runningLaunch", "launch-1");
  vi.mocked(api.getLaunch).mockRejectedValueOnce(new TypeError("Failed to fetch")).mockResolvedValueOnce(launchOf(plan));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await screen.findByText("This run used 15.0% fewer tokens");
  expect(api.getLaunch).toHaveBeenCalledTimes(2);
});

it("a launch that ended long before this visit is not shown again", async () => {
  localStorage.setItem("tailor.runningLaunch", "launch-1");
  const onCreated = vi.fn();
  vi.mocked(api.getLaunch).mockResolvedValue(launchOf(plan, { updated_at: "2026-12-01T00:00:00Z" }));
  render(<Tailor onExit={vi.fn()} onCreated={onCreated} />);

  await waitFor(() => expect(localStorage.getItem("tailor.runningLaunch")).toBeNull());
  expect(screen.queryByText("This run used 15.0% fewer tokens")).toBeNull();
  expect(onCreated).not.toHaveBeenCalled();
});

it("picks up a remembered launch once, even in React's strict mode", async () => {
  localStorage.setItem("tailor.runningLaunch", "launch-1");
  const onCreated = vi.fn();
  vi.mocked(api.getLaunch).mockResolvedValue(launchOf(plan));
  render(
    <StrictMode>
      <Tailor onExit={vi.fn()} onCreated={onCreated} />
    </StrictMode>,
  );

  await screen.findByText("This run used 15.0% fewer tokens");
  expect(onCreated).toHaveBeenCalledTimes(1);
});

it("the pop-up after Create takes the visitor's own repo, and shows the agent's summary of it", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  vi.mocked(api.startLaunch).mockResolvedValue(
    launchOf(plan, { repo: "octocat/Hello-World", result: { ...result, answer: "A tiny demo repo. Mostly text. One commit." } }),
  );
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await userEvent.click(await screen.findByRole("button", LAUNCH_BUTTON));
  await userEvent.type(screen.getByLabelText(/Your GitHub repo/), "https://github.com/octocat/Hello-World");
  // Locally there is no access code to ask for.
  expect(screen.queryByLabelText("Access code")).toBeNull();
  await confirmLaunch();

  expect(api.startLaunch).toHaveBeenCalledWith(plan.fields, expect.any(String), undefined, "https://github.com/octocat/Hello-World");
  expect(await screen.findByText("First run on octocat/Hello-World")).toBeTruthy();
  expect(screen.getByText("A tiny demo repo. Mostly text. One commit.")).toBeTruthy();
});

it("after a lost answer, Create again keeps the repo link and the key, so no second agent is made", async () => {
  vi.mocked(api.sendChat).mockResolvedValue(PLAN_REPLY);
  // Every automatic retry is lost too: the page gives up and lets the visitor press Create again.
  vi.mocked(api.startLaunch)
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockResolvedValueOnce(launchOf(plan, { repo: "octocat/Hello-World" }));
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Summarize my inbox. Budget $30.");
  await userEvent.click(await screen.findByRole("button", LAUNCH_BUTTON));
  await userEvent.type(screen.getByLabelText(/Your GitHub repo/), "https://github.com/octocat/Hello-World");
  await confirmLaunch();
  await screen.findByText(/it is not clear whether the setup started/);

  await userEvent.click(screen.getByRole("button", LAUNCH_BUTTON));
  expect(screen.getByLabelText(/Your GitHub repo/)).toHaveProperty("value", "https://github.com/octocat/Hello-World");
  await confirmLaunch();
  await screen.findByText("First run on octocat/Hello-World");

  const keys = new Set(vi.mocked(api.startLaunch).mock.calls.map((call) => call[1]));
  expect(keys.size).toBe(1);
});

it("counts a frequency lowered in the chat as an accepted change on the card", async () => {
  const lowered: Plan = { ...plan, fields: { ...plan.fields, runs_per_day: 24, runs_per_day_lowered_from: 1000 } };
  vi.mocked(api.sendChat).mockResolvedValue({ ...PLAN_REPLY, plan: lowered, suggestion: null });
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);

  await say("Build a weather forecast system that updates 1000 times a day. 24 should be good. $30");
  expect(await screen.findByText(/1 change accepted \(1000 → 24 runs\/day\)/)).toBeTruthy();
});

// ----- A reload keeps the conversation -----

it("brings the conversation back after a reload, and Exit clears it", async () => {
  vi.mocked(api.sendChat).mockResolvedValueOnce(BUDGET_QUESTION).mockResolvedValueOnce(PLAN_REPLY);
  const onExit = vi.fn();
  render(<Tailor onExit={onExit} onCreated={vi.fn()} />);
  await say("Summarize my inbox");
  await screen.findByText("What is your monthly budget?");

  // A reload: the component starts again from what the tab kept.
  cleanup();
  render(<Tailor onExit={onExit} onCreated={vi.fn()} />);
  expect(await screen.findByText("Summarize my inbox")).toBeTruthy();
  await screen.findByText("What is your monthly budget?");
  // The chat goes on from where it was: the state from the last reply is sent back.
  await say("about 30");
  expect(api.sendChat).toHaveBeenLastCalledWith("about 30", { asked: 1 });
  await screen.findByText("Your plan");
  // Not greeted a second time.
  expect(screen.getAllByText(INTRO)).toHaveLength(1); // brought back at once, not typed again

  // The plan card survives a reload too, and can still be launched.
  cleanup();
  render(<Tailor onExit={onExit} onCreated={vi.fn()} />);
  expect(await screen.findByText("Your plan")).toBeTruthy();
  expect(screen.getByRole("button", LAUNCH_BUTTON)).toHaveProperty("disabled", false);

  await userEvent.click(screen.getByRole("button", { name: "Exit to dashboard" }));
  expect(onExit).toHaveBeenCalled();
  expect(sessionStorage.getItem("tailor.chat")).toBeNull();
});

it("ignores a saved conversation it cannot read", async () => {
  sessionStorage.setItem("tailor.chat", "{not json");
  render(<Tailor onExit={vi.fn()} onCreated={vi.fn()} />);
  expect(await screen.findByText(INTRO)).toBeTruthy();
});
