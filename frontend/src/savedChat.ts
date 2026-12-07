// The conversation, kept in the browser tab (sessionStorage) so a reload brings it
// back where it was: the messages, what the chat knows, the plan cards and which
// one may still be launched. "Exit to dashboard" clears it: the next visit starts fresh.
//
// sessionStorage, not localStorage: it lives only as long as this tab, and nothing in
// it is secret (no access code is ever stored). A launch still running is followed
// separately (launches.ts), because it must survive even a closed tab.

import type { ChatState, Message } from "./types";

const KEY = "tailor.chat";
// Bumped when the saved shape changes, so an old save is ignored, never misread.
const VERSION = 1;

export interface SavedChat {
  messages: Message[];
  chatState: ChatState;
  askingForTask: boolean;
  launchablePlanId: number | null;
  nextId: number;
  greeted: boolean;
  lastRepoUrls: Record<number, string>;
  /** The Idempotency-Key of each plan's launch, so Create after a reload asks for the same launch. */
  launchKeys: [string, string][];
}

export function loadChat(): SavedChat | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    const saved = JSON.parse(raw);
    if (saved?.version !== VERSION || !Array.isArray(saved.chat?.messages)) return null;
    const chat = saved.chat as SavedChat;
    // A plan that was being recomputed when the page went away: show its last confirmed state.
    chat.messages = chat.messages.map((message) =>
      message.kind === "plan" && message.updating
        ? { ...message, fields: message.plan.fields, answered: message.confirmedAnswered, updating: false }
        : message,
    );
    return chat;
  } catch {
    return null; // storage blocked, or a save we cannot read: start fresh
  }
}

export function saveChat(chat: SavedChat): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ version: VERSION, chat }));
  } catch {
    // Storage full or blocked: the chat still works, it just will not survive a reload.
  }
}

export function clearChat(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // nothing to clear
  }
}
