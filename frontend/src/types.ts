// The shapes of the JSON the Python backend sends and expects.
// Field names are snake_case because they come straight from Python
// (see backend/planning/sizing.py and backend/runta/flow.py).

export interface Status {
  mock_mode: boolean;
  provider_ready: boolean;
  dashboard_url: string;
  prices_as_of: string;
  /** Tailor's introduction, shown before the user types. */
  greeting: string;
}

export type TaskSize = "S" | "M" | "L";
/** How the runtime lives between runs. See backend/planning/sizing.py. */
export type Usage = "always_on" | "shut_down_after_run" | "test";

/** The task fields: extracted from the conversation, then editable on the plan card. */
export interface TaskFields {
  task_size: TaskSize;
  usage: Usage;
  budget_usd: number | null;
  runs_per_day: number;
  /** True when the user never said how often it runs and the backend assumed 1. */
  runs_per_day_is_default: boolean;
  /** Only used to pick Tailor's suggestions. */
  task_kind: "reading" | "scraping" | "other";
  /** Must it keep files, a login session or a cache between runs? */
  needs_state: boolean;
  /** True when nobody said, and the chat assumed it keeps nothing. Shown on the card. */
  needs_state_is_assumed: boolean;
  /** Needs a login or a key: Tailor suggests Runta secrets. */
  needs_credentials: boolean;
  /** Websites the user named: Tailor suggests allowing only these. */
  target_domains: string[];
}

export type IdlePolicy = { mode: "disabled" } | { mode: string; suspend_after_secs: number };
export type ShutdownPolicy = { mode: "disabled" } | { mode: "enabled"; after_seconds: number };

export interface CostEstimate {
  cost_per_day_usd: number;
  cost_per_month_usd: number;
  /** The same size running 24 hours a day with no auto-suspend, for comparison. */
  always_on_cost_per_month_usd: number;
  budget_usd: number | null;
  over_budget: boolean;
  days_budget_lasts: number | null;
}

export interface Plan {
  fields: TaskFields;
  vcpus: number;
  memory_mib: number;
  disk_gib: number;
  idle_policy: IdlePolicy;
  auto_shutdown_policy: ShutdownPolicy;
  run_minutes: number;
  estimate: CostEstimate;
}

/** One change Tailor suggests, with its reason. See backend/planning/suggest.py. */
export interface Change {
  title: string;
  why: string;
  /** False for advice this prototype cannot apply (network rules). */
  applied: boolean;
}

/** Tailor's suggestion. `plan` is null when none of the changes can be applied. */
export interface Suggestion {
  changes: Change[];
  plan: Plan | null;
}

/** A plan for the fields the user asked for, and Tailor's suggestion (null when no rule fires). */
export interface PlanReply {
  plan: Plan;
  suggestion: Suggestion | null;
}

/** Token savings as reported by Runta for the first run. */
export interface Savings {
  tokens_before: number;
  saved_tokens: number;
  percent: number;
  compressed_requests: number;
}

export interface LaunchResult {
  agent_id: string;
  applied_idle_policy: IdlePolicy;
  applied_auto_shutdown_policy: ShutdownPolicy;
  savings: Savings | null;
  /** True when the run succeeded but Runta's savings could not be read. */
  savings_read_failed: boolean;
}

/** The fields the chat may ask a follow-up question about. */
/**
 * What the chat knows so far (task, runs per day, budget, what it asked).
 * The backend keeps no conversation: the page sends this back with each message,
 * as it got it, and never looks inside. See backend/planning/conversation.py.
 */
export type ChatState = Record<string, unknown>;

/** One chat turn from the backend: a question about a missing slot, or the finished plan. */
export type ChatReply =
  | { question: { slot: string; text: string }; state: ChatState; plan?: undefined }
  | (PlanReply & { text: string; state: ChatState; question?: undefined });

/** Something to show in the conversation, before it has been given an id. */
export type NewMessage =
  | { kind: "user" | "assistant" | "error"; text: string }
  | {
      kind: "plan";
      /** The settings the card shows. Ahead of `plan.fields` while a change is being recomputed. */
      fields: TaskFields;
      /** The last plan the backend computed: what the card prices and what Launch sends. */
      plan: Plan;
      suggestion: Suggestion | null;
      /** True after "Keep mine": hides the suggestion until the next change. */
      keptMine: boolean;
      /** The user's own fields, kept after they take the suggestion so they can switch back. */
      fieldsBeforeSuggestion: TaskFields | null;
      /** True while a change is being recomputed: Launch and the suggestion buttons wait. */
      updating: boolean;
    }
  | { kind: "result"; plan: Plan; result: LaunchResult }
  | { kind: "report"; text: string };

/** One entry in the conversation shown on screen. The id tells React which is which. */
export type Message = NewMessage & { id: number };
