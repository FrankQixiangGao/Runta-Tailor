// Calls to our own local backend. Same origin only: the page never talks to
// Runta or Anthropic directly and never sees an API key.

import type { ChatReply, ChatState, LaunchResult, Plan, PlanReply, Status, TaskFields, Topic } from "./types";

export const OUTDATED_SERVER =
  "The server running now is older than this page. Stop it, start it again (for example `make mock`), and reload the page.";

async function request<T>(path: string, body?: unknown): Promise<T> {
  const options: RequestInit = body
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : {};
  const response = await fetch(path, options);
  // Every answer from our backend is JSON; anything else means it is not running properly.
  const data = await response.json().catch(() => ({}));
  // A 404 with no message of ours: this page is newer than the server that is running.
  if (response.status === 404 && data.error === undefined) throw new Error(OUTDATED_SERVER);
  if (!response.ok) throw new Error(data.error ?? "Request failed.");
  return data as T;
}

/** Is this mock mode, and is a model provider set up in Runta? */
export function getStatus(): Promise<Status> {
  return request("/api/status");
}

/**
 * One chat turn. The backend keeps no conversation, so we send the new message
 * with the state from the last reply, and keep the state that comes back.
 */
export function sendChat(message: string, state: ChatState): Promise<ChatReply> {
  return request("/api/chat", { message, state });
}

/**
 * Recomputes the plan, and Tailor's next suggestion, after an edit on the plan card or
 * an answer to a suggestion. `answered` are the topics already answered. Creates nothing.
 */
export function getPlan(fields: TaskFields, answered: Topic[]): Promise<PlanReply> {
  return request("/api/plan", { fields, answered });
}

/**
 * Creates the agent and does the first run. Only the task fields are sent: the
 * backend rebuilds the plan itself, so the page cannot choose sizes or policies.
 */
export function launch(fields: TaskFields): Promise<{ plan: Plan; result: LaunchResult }> {
  return request("/api/launch", { fields });
}
