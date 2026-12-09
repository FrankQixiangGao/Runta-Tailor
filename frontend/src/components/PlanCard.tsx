// The plan, shown before anything is created in Runta. Built to be scanned, top down:
//   1. the monthly cost (big), what it saves, whether it fits the budget;
//   2. Tailor's suggestion, ONE at a time, with [Accept] [Keep mine];
//   3. the four settings the user can change;
//   4. once fitted: a one-line summary and the Create button;
//   5. everything else (sizes, policies, assumptions) folded into "Details & assumptions".
// This component only draws: Tailor.tsx asks the backend to recompute after a change.

import { useEffect, useId, useState } from "react";
import { type LaunchChoices, LaunchDialog } from "./LaunchDialog";
import {
  budgetFitText,
  describeShutdown,
  describeSuspend,
  dollars,
  lifetimeLabel,
  runsPerDayText,
  savingText,
  SIZE_NAMES,
  LIFETIMES,
  lifetimeOf,
} from "../format";
import type { Answer, Plan, PublicDemoStatus, Suggestion, TaskFields, TaskSize } from "../types";

// The same limits the backend checks (backend/planning/sizing.py).
const MAX_RUNS_PER_DAY = 1000;
const MAX_BUDGET_USD = 1_000_000;

interface Props {
  /** The settings the controls show. Ahead of `plan.fields` while `updating`. */
  fields: TaskFields;
  /** The last plan the backend computed: what is priced and what Create sends. */
  plan: Plan;
  /** Tailor's next suggestion, or null when the plan is fitted. */
  suggestion: Suggestion | null;
  /** The suggestions answered so far. */
  answered: Answer[];
  pricesAsOf: string;
  /** Where the "idle time costs nothing" assumption comes from (from /v1/status). */
  idleBillingNote: string;
  /** False once this plan was launched, replaced by a newer one, or while busy. */
  editable: boolean;
  /** True while a change is being recomputed. */
  updating: boolean;
  onChangeFields: (fields: TaskFields) => void;
  /** "Accept" (true) or "Keep mine" (false) on the current suggestion. */
  onAnswer: (accepted: boolean) => void;
  /** The public demo's rules; null when running locally. */
  publicDemo: PublicDemoStatus | null;
  /** What the pop-up after Create collected: the access code (public demo) and an optional repo link. */
  onLaunch: (choices: LaunchChoices) => void;
  /** True in mock mode: Create makes nothing real. */
  mockMode: boolean;
  /** The repo link last sent for this plan, put back in the pop-up when Create is pressed again. */
  lastRepoUrl: string;
}

export function PlanCard(props: Props) {
  const { fields, plan, suggestion, answered, pricesAsOf, idleBillingNote, editable, updating, publicDemo } = props;
  const { estimate } = plan;
  // Number boxes that hold something invalid right now ("", "0", "abc"), by name.
  const [invalidBoxes, setInvalidBoxes] = useState<Record<string, boolean>>({});
  // True while the pop-up after Create is open (repo link, and the access code on the public demo).
  const [launchDialogOpen, setLaunchDialogOpen] = useState(false);
  const hasInvalidBox = Object.values(invalidBoxes).some(Boolean);
  // Answering uses the last reply, so wait for the newest one.
  const canChoose = editable && !updating;
  // The public demo may be switched off or out of launches.
  const demoRefusal = publicDemo ? publicDemoRefusal(publicDemo) : null;
  // Create sends `plan`, so it must match what the card shows.
  const canLaunch = canChoose && !hasInvalidBox && demoRefusal === null;
  const saving = savingText(estimate);
  const budgetFit = budgetFitText(estimate);
  // Honest counts: a change that was applied, and advice that changed nothing.
  const changesAccepted = answered.filter((answer) => answer.accepted && answer.change.applied).length;
  const tipsNoted = answered.filter((answer) => answer.accepted && !answer.change.applied).length;
  // Lowered in the chat after Tailor's push-back ("1000 → 24 runs/day"), while it still is lower.
  const loweredFrom = fields.runs_per_day_lowered_from;
  const loweredInChat =
    loweredFrom !== null && fields.runs_per_day < loweredFrom ? `${loweredFrom} → ${fields.runs_per_day} runs/day` : null;
  const ids = useId();

  function setBoxValidity(name: string, valid: boolean) {
    setInvalidBoxes((previous) => (previous[name] === !valid ? previous : { ...previous, [name]: !valid }));
  }

  function change(changes: Partial<TaskFields>) {
    props.onChangeFields({ ...fields, ...changes });
  }

  return (
    <section className="card">
      <p className="label">Your plan</p>

      {/* 1. The cost. The key makes it flash each time the number changes. The tag
          says it is an estimate of the runtime only, not a measured, all-in price. */}
      <p className="price flash" key={dollars(estimate.cost_per_month_usd)}>
        ≈ {dollars(estimate.cost_per_month_usd)} / month <span className="price-tag">estimate · runtime only</span>
      </p>
      {(saving || budgetFit) && (
        <p className="saving">
          {saving}
          {saving && budgetFit && " · "}
          {/* Red only when over budget. */}
          {budgetFit && <span className={estimate.over_budget ? "over" : undefined}>{budgetFit}</span>}
        </p>
      )}
      {/* The one assumption the price rests on most: said where the price is, not only in Details. */}
      <p className="assumption">
        Idle time (suspended or shut down) counted as free: {idleBillingNote}.
      </p>

      {/* 2. Tailor's suggestion, one at a time. Announced to screen readers as it changes. */}
      <div aria-live="polite">
        {suggestion && (
          <SuggestionCard
            suggestion={suggestion}
            number={answered.length + 1}
            canChoose={canChoose}
            onAnswer={props.onAnswer}
          />
        )}
      </div>

      {/* 3. The four settings. */}
      <dl className="fields">
        <dt>
          <label htmlFor={`${ids}-size`}>Task size</label>
        </dt>
        <dd>
          <select
            id={`${ids}-size`}
            value={fields.task_size}
            disabled={!editable}
            onChange={(event) => change({ task_size: event.target.value as TaskSize })}
          >
            {Object.entries(SIZE_NAMES).map(([size, name]) => (
              <option key={size} value={size}>
                {name}
              </option>
            ))}
          </select>
        </dd>

        <dt>
          <label htmlFor={`${ids}-runs`}>Runs per day</label>
        </dt>
        <dd>
          <NumberInput
            id={`${ids}-runs`}
            value={fields.runs_per_day}
            disabled={!editable}
            isValid={(runs) => runs !== null && runs > 0 && runs <= MAX_RUNS_PER_DAY}
            onValidityChange={(valid) => setBoxValidity("runs", valid)}
            onChange={(runs) => change({ runs_per_day: runs as number, runs_per_day_is_default: false })}
          />
        </dd>

        <dt>
          <label htmlFor={`${ids}-usage`}>Lifetime</label>
        </dt>
        <dd>
          <select
            id={`${ids}-usage`}
            value={lifetimeOf(fields).key}
            disabled={!editable}
            onChange={(event) => {
              const picked = LIFETIMES.find((lifetime) => lifetime.key === event.target.value) ?? LIFETIMES[1];
              change({ usage: picked.usage, quick_suspend: picked.quickSuspend });
            }}
          >
            {LIFETIMES.map((lifetime) => (
              <option key={lifetime.key} value={lifetime.key}>
                {lifetime.name}
              </option>
            ))}
          </select>
        </dd>

        <dt>
          <label htmlFor={`${ids}-budget`}>Budget / month</label>
        </dt>
        <dd>
          <NumberInput
            id={`${ids}-budget`}
            value={fields.budget_usd}
            placeholder="No budget"
            min={0}
            disabled={!editable}
            isValid={(budget) => budget === null || (budget >= 0 && budget <= MAX_BUDGET_USD)}
            onValidityChange={(valid) => setBoxValidity("budget", valid)}
            onChange={(budget) => change({ budget_usd: budget })}
          />
        </dd>
      </dl>

      {/* 4. Fitted: no suggestion left. */}
      {!suggestion && (
        <>
          <p className="fitted" aria-live="polite">
            <strong>Fitted.</strong> {fittedSummary(changesAccepted, tipsNoted, loweredInChat)} · ≈{" "}
            {dollars(estimate.cost_per_month_usd)} / month
          </p>
          <button
            type="button"
            disabled={!canLaunch}
            onClick={() => setLaunchDialogOpen(true)}
          >
            Create runtime and do a first run
          </button>
          {launchDialogOpen && (
            <LaunchDialog
              note={
                publicDemo
                  ? publicDemoNote(publicDemo)
                  : props.mockMode
                    ? "Mock mode: nothing is created in Runta."
                    : "This creates one billable runtime in your Runta account."
              }
              needsAccessCode={publicDemo !== null}
              initialRepoUrl={props.lastRepoUrl}
              onCancel={() => setLaunchDialogOpen(false)}
              onSubmit={(choices) => {
                setLaunchDialogOpen(false);
                props.onLaunch(choices);
              }}
            />
          )}
          {publicDemo ? (
            <p className="muted">{demoRefusal ?? publicDemoNote(publicDemo)}</p>
          ) : (
            <p className="muted">In live mode this creates one billable runtime in your Runta account.</p>
          )}
        </>
      )}
      {editable && hasInvalidBox && (
        <p className="muted" role="alert">
          A setting above is not a valid number. Fix it first.
        </p>
      )}

      {/* 5. Everything else, for whoever wants it. Every assumption stays written down. */}
      <details className="details">
        <summary>Details &amp; assumptions</summary>
        <dl>
          <dt>Run length</dt>
          <dd>About {plan.run_minutes} min per run (assumed for this task size)</dd>
          <dt>Runs per day</dt>
          <dd>
            {runsPerDayText(fields.runs_per_day)}
            {fields.runs_per_day_is_default && " (assumed: you did not say)"}
          </dd>
          <dt>Lifetime</dt>
          <dd>
            {lifetimeLabel(fields)}
          </dd>
          <dt>Size</dt>
          <dd>
            {plan.vcpus} vCPU (fixed by Runta), {plan.memory_mib} MiB memory, {plan.disk_gib} GiB disk: our estimate for
            this task size, used for the price; this prototype does not resize the runtime
          </dd>
          <dt>Auto-suspend</dt>
          <dd>{describeSuspend(plan.idle_policy)} (set by the lifetime)</dd>
          <dt>Auto-shutdown</dt>
          <dd>{describeShutdown(plan.auto_shutdown_policy)} (follows lifetime)</dd>
          <dt>Network</dt>
          <dd>Allow only the sites this task needs (recommended, not applied in this prototype)</dd>
          <dt>Budget</dt>
          <dd>A warning from this tool only; Runta does not enforce it</dd>
        </dl>

        {(answered.length > 0 || suggestion) && (
          <>
            <p className="label">Tailor's suggestions</p>
            <ul>
              {answered.map(({ change: answeredChange, accepted }) => (
                <li key={answeredChange.topic}>
                  {accepted ? "Accepted" : "Kept mine"}: {answeredChange.title}.
                  {answeredChange.details && ` ${answeredChange.details}`}
                </li>
              ))}
              {suggestion && (
                <li>
                  Open: {suggestion.change.title}.{suggestion.change.details && ` ${suggestion.change.details}`}
                </li>
              )}
            </ul>
          </>
        )}

        <p>
          How we estimate: unit prices as of {pricesAsOf} times size times the hours the runtime is up (running,
          or waiting idle before it suspends). "Left on 24/7" is the same size with no auto-suspend, what a new
          runtime does by default. A suspended or shut-down runtime is counted as free: Runta's daily billing for
          Dec 3-5 charged memory and disk only for the hours a runtime ran, and nothing while it was paused.
          Runta has not confirmed this. Model (token) fees are not included. Scheduling is not included in this
          prototype: Create does one first run now.
        </p>
      </details>
    </section>
  );
}

/** "1 change accepted · 1 tip noted", "No changes accepted". */
/**
 * "1 change accepted (1000 → 24 runs/day) · 1 tip noted". `loweredInChat` is the
 * frequency the user lowered after the chat's push-back, which counts like [Accept].
 */
function fittedSummary(changes: number, tips: number, loweredInChat: string | null): string {
  const total = changes + (loweredInChat ? 1 : 0);
  let changesText = total === 0 ? "No changes accepted" : `${total} change${total === 1 ? "" : "s"} accepted`;
  if (loweredInChat) changesText += ` (${loweredInChat})`;
  return tips === 0 ? changesText : `${changesText} · ${tips} tip${tips === 1 ? "" : "s"} noted`;
}

interface SuggestionCardProps {
  suggestion: Suggestion;
  /** 1, 2 or 3: Tailor makes at most three. */
  number: number;
  canChoose: boolean;
  onAnswer: (accepted: boolean) => void;
}

/** One suggestion: what to change (and what it would cost), one reason, two buttons. */
function SuggestionCard({ suggestion, number, canChoose, onAnswer }: SuggestionCardProps) {
  const { change, plan } = suggestion;
  return (
    <div className="suggestion">
      <p className="label">Tailor suggests · {number} of up to 3</p>
      {/* Advice changes nothing in this prototype: say so where it is decided, not only in Details. */}
      {!change.applied && <p className="price-tag">advice · not applied in this prototype</p>}
      <p className="suggestion-head">
        {change.title}
        {plan && ` → ≈ ${dollars(plan.estimate.cost_per_month_usd)} / month`}
      </p>
      <p className="suggestion-why">{change.why}</p>
      <div className="choices">
        <button type="button" disabled={!canChoose} onClick={() => onAnswer(true)}>
          Accept
        </button>
        <button type="button" className="secondary" disabled={!canChoose} onClick={() => onAnswer(false)}>
          Keep mine
        </button>
      </div>
    </div>
  );
}

interface NumberInputProps {
  id: string;
  value: number | null;
  placeholder?: string;
  min?: number;
  disabled: boolean;
  /** `null` means the box is empty. */
  isValid: (value: number | null) => boolean;
  /** Told whenever the box turns valid or invalid, so the card can hold Launch. */
  onValidityChange: (valid: boolean) => void;
  onChange: (value: number | null) => void;
}

/**
 * A number box that reports only valid values. While the user types something
 * invalid (or half-typed, like "1."), the plan keeps its last valid value.
 */
function NumberInput(props: NumberInputProps) {
  const { id, value, placeholder, min, disabled, isValid, onValidityChange, onChange } = props;
  const [text, setText] = useState(value === null ? "" : String(value));
  const valid = isValid(parse(text));

  useEffect(() => {
    onValidityChange(valid);
    // Runs only when validity flips.
  }, [valid]);

  // When the value changes from outside (e.g. Tailor's suggestion was taken), show it.
  useEffect(() => {
    if (parse(text) !== value) setText(value === null ? "" : String(value));
    // Runs only when the value from outside changes, not on every keystroke.
  }, [value]);

  return (
    <input
      id={id}
      type="number"
      inputMode="decimal"
      min={min}
      step="any"
      value={text}
      placeholder={placeholder}
      disabled={disabled}
      aria-invalid={!valid}
      onChange={(event) => {
        setText(event.target.value);
        const parsed = parse(event.target.value);
        if (isValid(parsed) && parsed !== value) onChange(parsed);
      }}
    />
  );
}

/** "" -> null, "12" -> 12, "abc" -> NaN (never valid). */
function parse(text: string): number | null {
  return text.trim() === "" ? null : Number(text);
}

/** Why the public demo cannot create an agent right now, or null when it can. */
function publicDemoRefusal(demo: PublicDemoStatus): string | null {
  if (!demo.launch_enabled) return "Creating runtimes is switched off for this demo right now.";
  if (demo.launches_left === 0) return "This demo has created as many runtimes as it may for now. Please try again tomorrow.";
  return null;
}

/** What "Create" does on the public demo, said before the visitor clicks it. */
function publicDemoNote(demo: PublicDemoStatus): string {
  return (
    "This creates one real runtime in Runta. It needs an access code. On this demo the runtime shuts " +
    `down ${demo.shutdown_after_minutes} minutes after it is created, whatever the plan says, and is ` +
    `deleted ${demo.delete_after_minutes} minutes after it is created.`
  );
}
