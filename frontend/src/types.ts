// The shapes of the JSON the Python backend sends and expects.
// Field names are snake_case because they come straight from Python
// (see backend/planning/sizing.py and backend/runta/flow.py).

export interface Status {
  mock_mode: boolean;
  provider_ready: boolean;
  dashboard_url: string;
  prices_as_of: string;
  /** Where the "idle time costs nothing" assumption comes from. Shown next to every estimate. */
  idle_billing_note: string;
  /** Tailor's introduction, shown before the user types. */
  greeting: string;
  /** The public demo's rules; null when run locally. */
  public_demo: PublicDemoStatus | null;
}

/** The steps of a launch, in order (backend/runta/flow.py, Step). */
export type LaunchStep = "creating_agent" | "starting_runtime" | "applying_policy" | "first_run" | "reading_savings";

/** An API error, as every endpoint returns it (backend/api/errors.py). */
export interface ApiErrorBody {
  /** For the page to decide what to do, such as "access_code_invalid". */
  code: string;
  /** Safe to show. */
  message: string;
  /** Whether sending the same request again later can work. */
  retryable: boolean;
}

/** One "create agent and do a first run", as GET /v1/launches/{id} returns it. */
export interface Launch {
  id: string;
  /** running (see `step`), succeeded (see `result`) or failed (see `error`). */
  status: "running" | "succeeded" | "failed";
  /** The step in progress; null before the first one and once it has ended. */
  step: LaunchStep | null;
  plan: Plan;
  result: LaunchResult | null;
  error: ApiErrorBody | null;
  agent_id: string | null;
  /** The visitor's GitHub repo ("owner/name") the first run worked on; null for the sample task. */
  repo: string | null;
  /** When the public demo deletes the agent (ISO time); null when run locally. */
  deletes_at: string | null;
  /** When it last changed (ISO time). */
  updated_at: string;
}

/** The public demo's rules, so the page can explain them before "Create". */
export interface PublicDemoStatus {
  /** False when the kill switch is on: no agent can be created. */
  launch_enabled: boolean;
  /** How many more agents the demo may create right now (daily and total caps). */
  launches_left: number;
  /** Every demo agent is deleted this many minutes after it is created. */
  delete_after_minutes: number;
  /** ...and shut down this many minutes after it is created, before that. */
  shutdown_after_minutes: number;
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
  /** True when the chat already pushed back on the frequency: the card does not repeat it. */
  runs_per_day_confirmed: boolean;
  /** The frequency first asked for, when the user lowered it after the chat's push-back; else null. */
  runs_per_day_lowered_from: number | null;
  /** Only used to pick Tailor's suggestions. */
  task_kind: "reading" | "scraping" | "other";
  /** Always-on only: suspend after 4 idle minutes instead of 15 (Tailor's suggestion). */
  quick_suspend: boolean;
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

/** What a suggestion is about. Answered topics never come back. See backend/planning/suggest.py. */
export type Topic = "suspend" | "budget" | "runs" | "network" | "secrets";

/** One change Tailor suggests, with its reason. */
export interface Change {
  topic: Topic;
  title: string;
  /** One sentence, shown on the card. */
  why: string;
  /** Caveats, shown under "Details & assumptions". */
  details: string;
  /** False for advice this prototype cannot apply (network, secrets, "does not fit"). */
  applied: boolean;
}

/** Tailor's next suggestion. `plan` is the plan with the change, or null for advice. */
export interface Suggestion {
  change: Change;
  plan: Plan | null;
}

/** How the user answered one suggestion. */
export interface Answer {
  change: Change;
  /** True for "Accept", false for "Keep mine". */
  accepted: boolean;
}

/** A plan, and Tailor's next suggestion (null when the plan is fitted). */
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
  /** The agent's reply to the first run (model-written: shown as plain text), or null. */
  answer: string | null;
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
      /** The suggestions answered so far, in order. Ahead of the backend while `updating`. */
      answered: Answer[];
      /** `answered` as of the last plan the backend returned: what a failed update goes back to. */
      confirmedAnswered: Answer[];
      /** True while a change is being recomputed: Create and the suggestion buttons wait. */
      updating: boolean;
    }
  /** `deletesAt`: when the public demo deletes this agent (ISO time), or null. */
  | { kind: "result"; plan: Plan; result: LaunchResult; deletesAt: string | null; repo: string | null }
  | { kind: "report"; text: string };

/** One entry in the conversation shown on screen. The id tells React which is which. */
export type Message = NewMessage & { id: number };

/** A runtime created in this session, listed on the mock dashboard with Tailor's estimate. */
export interface CreatedRuntime {
  agentId: string;
  plan: Plan;
}
