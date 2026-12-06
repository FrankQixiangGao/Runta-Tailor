// Calls to our own local backend. Same origin only: the page never talks to
// Runta or Anthropic directly and never sees an API key.

import type { ChatReply, LaunchResult, Plan, QuestionField, Status, TaskFields } from "./types";

async function request<T>(path: string, body?: unknown): Promise<T> {
  const options: RequestInit = body
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : {};
  const response = await fetch(path, options);
  // Every answer from our backend is JSON; anything else means it is not running properly.
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error ?? "Request failed.");
  return data as T;
}

/** Is this mock mode, and is a model provider set up in Runta? */
export function getStatus(): Promise<Status> {
  return request("/api/status");
}

/**
 * One chat turn. The backend keeps no conversation, so we send the task
 * description and every follow-up answer so far, each time.
 */
export function sendChat(description: string, answers: Partial<Record<QuestionField, string>>): Promise<ChatReply> {
  return request("/api/chat", { description, answers });
}

/**
 * Creates the agent and does the first run. Only the four fields are sent: the
 * backend rebuilds the plan itself, so the page cannot choose sizes or policies.
 */
export function launch(fields: TaskFields): Promise<{ plan: Plan; result: LaunchResult }> {
  return request("/api/launch", { fields });
}
