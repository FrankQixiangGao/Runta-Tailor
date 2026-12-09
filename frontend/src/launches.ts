// Following a launch: the backend creates the agent in the background, and the page
// asks how it is doing every few seconds until it has ended (backend/api/launches.py).
//
// The launch id is also kept in the browser (localStorage) while it runs, so a
// reload, or opening the page again, picks the same launch up instead of losing it.

import * as api from "./api";
import type { Launch, LaunchStep } from "./types";

/** How often to ask. An object, so tests can make it 0. */
export const polling = { intervalMs: 2000 };

/** Give up after this many failed asks in a row (about half a minute of no network). */
const MAX_FAILED_POLLS = 15;

const STEPS: Record<LaunchStep, string> = {
  creating_agent: "Creating the runtime",
  starting_runtime: "Waiting for its runtime to start",
  applying_policy: "Applying the suspend and token-saving policies",
  first_run: "Doing one sample run",
  reading_savings: "Reading the token savings Runta reports",
};
const STEP_ORDER = Object.keys(STEPS) as LaunchStep[];

/** "Step 4 of 5: Doing one sample run…", for the line the chat shows while waiting. */
export function stepText(step: LaunchStep | null): string {
  if (step === null) return "Starting…";
  return `Step ${STEP_ORDER.indexOf(step) + 1} of ${STEP_ORDER.length}: ${STEPS[step]}…`;
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * True for a failure after which the server may still have done the work: no
 * answer at all, a server error, or an answer that is not ours (a proxy's page).
 * False for a clear refusal (wrong code, a limit, bad input): nothing was done.
 */
export function mayHaveReachedServer(error: unknown): boolean {
  return !(error instanceof api.ApiRequestError) || error.status >= 500 || error.code === "unknown";
}

/**
 * Starts a launch, asking again with the SAME Idempotency-Key when the answer is
 * lost: if the first try did reach the server, the retry gets that launch back
 * instead of creating a second agent.
 */
export async function startLaunch(start: () => Promise<Launch>, tries = 3): Promise<Launch> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await start();
    } catch (error) {
      if (!mayHaveReachedServer(error) || attempt >= tries) throw error;
      await wait(polling.intervalMs * attempt);
    }
  }
}

/**
 * Asks for launch `id` until it has ended, telling `onUpdate` about each answer.
 * `known` is the launch as last seen, if any. A failed ask (the network blinked)
 * is tried again; only many in a row give up, and then the launch may well still
 * be running on the server.
 */
export async function followLaunch(id: string, onUpdate: (launch: Launch) => void, known?: Launch): Promise<Launch> {
  let launch = known;
  let failedInARow = 0;
  while (launch === undefined || launch.status === "running") {
    if (launch !== undefined || failedInARow > 0) await wait(polling.intervalMs);
    try {
      launch = await api.getLaunch(id);
      failedInARow = 0;
      onUpdate(launch);
    } catch (error) {
      // The launch is gone (an old id after the server's memory was cleared): stop asking.
      if (error instanceof api.ApiRequestError && error.code === "not_found") throw error;
      if (++failedInARow >= MAX_FAILED_POLLS) {
        throw new Error("Lost touch with the server. The setup may still be running: reload the page to check on it.");
      }
    }
  }
  return launch;
}

/** True for a launch that ended long ago: found in the browser days later, it is old news. */
export function endedLongAgo(launch: Launch, now = Date.now()): boolean {
  return launch.status !== "running" && now - Date.parse(launch.updated_at) > 15 * 60_000;
}

const STORAGE_KEY = "tailor.runningLaunch";

/** The launch this browser was following when the page was closed or reloaded, if any. */
export function rememberedLaunchId(): string | null {
  return localStorage.getItem(STORAGE_KEY);
}

export function rememberLaunch(id: string): void {
  localStorage.setItem(STORAGE_KEY, id);
}

export function forgetLaunch(): void {
  localStorage.removeItem(STORAGE_KEY);
}
