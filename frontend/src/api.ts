// Calls to our own backend (its API is under /v1; see /v1/docs). The page never
// talks to Runta or Anthropic directly and never sees an API key.
//
// Locally the backend serves this page, so the address is the page's own ("").
// The public demo's page is on Vercel and the backend on Cloud Run: there the
// build sets VITE_API_BASE_URL to the Cloud Run address.

import type { ApiErrorBody, ChatReply, ChatState, Launch, PlanReply, Status, TaskFields, Topic } from "./types";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "";

/** A request the backend refused, with its error code, so the page can act on the code. */
export class ApiRequestError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryable: boolean;

  constructor(error: ApiErrorBody, status: number) {
    super(error.message);
    this.status = status;
    this.code = error.code;
    this.retryable = error.retryable;
  }
}

export const OUTDATED_SERVER =
  "The server running now is older than this page. Stop it, start it again (for example `make mock`), and reload the page.";

async function request<T>(path: string, init: { body?: unknown; headers?: Record<string, string> } = {}): Promise<T> {
  const options: RequestInit =
    init.body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", ...init.headers },
          body: JSON.stringify(init.body),
        };
  const response = await fetch(API_BASE + path, options);
  // Every answer from our backend is JSON; anything else means it is not running properly.
  const data = await response.json().catch(() => ({}));
  // A 404 with no error of ours: this page is newer than the server that is running.
  if (response.status === 404 && data.error === undefined) throw new Error(OUTDATED_SERVER);
  if (!response.ok) {
    const error: ApiErrorBody = data.error ?? { code: "unknown", message: "Request failed.", retryable: false };
    throw new ApiRequestError(error, response.status);
  }
  return data as T;
}

/** Is this mock mode, is a model provider set up in Runta, and the public demo's rules. */
export function getStatus(): Promise<Status> {
  return request("/v1/status");
}

/**
 * One chat turn. The backend keeps no conversation, so we send the new message
 * with the state from the last reply, and keep the state that comes back.
 */
export function sendChat(message: string, state: ChatState): Promise<ChatReply> {
  return request("/v1/chat", { body: { message, state } });
}

/**
 * Recomputes the plan, and Tailor's next suggestion, after an edit on the plan card or
 * an answer to a suggestion. `answered` are the topics already answered. Creates nothing.
 */
export function getPlan(fields: TaskFields, answered: Topic[]): Promise<PlanReply> {
  return request("/v1/plans", { body: { fields, answered } });
}

/**
 * Starts creating the agent and its first run. Answers at once; follow it with
 * getLaunch. Only the task fields are sent: the backend rebuilds the plan itself,
 * so the page cannot choose sizes or policies.
 *
 * `idempotencyKey` is made once per plan: sending it again returns the same
 * launch, so a retry can never create a second agent. `accessCode` is needed only
 * on the public demo. `repoUrl` is an optional public GitHub repo for the first run.
 */
export function startLaunch(
  fields: TaskFields,
  idempotencyKey: string,
  accessCode?: string,
  repoUrl?: string,
): Promise<Launch> {
  const headers: Record<string, string> = { "Idempotency-Key": idempotencyKey };
  if (accessCode !== undefined) headers.Authorization = `Bearer ${accessCode}`;
  // JSON.stringify leaves repo_url out when it is undefined: the sample task then.
  return request("/v1/launches", { body: { fields, repo_url: repoUrl }, headers });
}

/** How a launch is doing. */
export function getLaunch(id: string): Promise<Launch> {
  return request(`/v1/launches/${encodeURIComponent(id)}`);
}
