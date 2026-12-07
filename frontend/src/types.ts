// The shapes of the JSON the Python backend sends and expects.
// Field names are snake_case because they come straight from Python
// (see backend/planning/sizing.py and backend/runta/flow.py).

export interface Status {
  mock_mode: boolean;
  provider_ready: boolean;
  dashboard_url: string;
  prices_as_of: string;
}

/** The four fields the backend extracted from the conversation. */
export interface TaskFields {
  task_size: "S" | "M" | "L";
  usage: "always_on" | "test";
  budget_usd: number | null;
  runs_per_day: number;
  /** True when the user never said how often it runs and the backend assumed 1. */
  runs_per_day_is_default: boolean;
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
export type QuestionField = "budget_usd" | "runs_per_day";

/** One chat turn from the backend: a greeting (no task yet), a follow-up question, or the finished plan. */
export type ChatReply =
  | { greeting: string; question?: undefined; plan?: undefined }
  | { question: { field: QuestionField; text: string }; greeting?: undefined; plan?: undefined }
  | { plan: Plan; greeting?: undefined; question?: undefined };

/** Something to show in the conversation, before it has been given an id. */
export type NewMessage =
  | { kind: "user" | "assistant" | "error"; text: string }
  | { kind: "plan"; plan: Plan }
  | { kind: "result"; plan: Plan; result: LaunchResult }
  | { kind: "report"; text: string };

/** One entry in the conversation shown on screen. The id tells React which is which. */
export type Message = NewMessage & { id: number };
