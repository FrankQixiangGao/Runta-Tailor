// The plan, shown before anything is created in Runta. The user can change any
// setting on it, and Tailor may suggest a cheaper setup next to theirs.
// This component only draws: App.tsx asks the backend to recompute after a change.

import { useEffect, useId, useState } from "react";
import {
  askedForText,
  budgetShareText,
  describeShutdown,
  describeSuspend,
  dollars,
  estimateLabel,
  lifetimeLabel,
  noSuspendText,
  overBudgetText,
  runsPerDayText,
  SIZE_NAMES,
  suggestedText,
  USAGE_NAMES,
} from "../format";
import type { Plan, Suggestion, TaskFields, TaskSize, Usage } from "../types";

// The same limits the backend checks (backend/planning/sizing.py).
const MAX_RUNS_PER_DAY = 1000;
const MAX_BUDGET_USD = 1_000_000;

interface Props {
  /** The settings the controls show. Ahead of `plan.fields` while `updating`. */
  fields: TaskFields;
  /** The last plan the backend computed: what is priced and what Launch sends. */
  plan: Plan;
  suggestion: Suggestion | null;
  /** True after "Keep mine": the suggestion is hidden until the next change. */
  keptMine: boolean;
  /** The user's own fields while Tailor's suggestion is in use, so they can switch back. */
  fieldsBeforeSuggestion: TaskFields | null;
  pricesAsOf: string;
  /** False once this plan was launched, replaced by a newer one, or while busy. */
  editable: boolean;
  /** True while a change is being recomputed. */
  updating: boolean;
  /** `fieldsBeforeSuggestion` is set only when the user takes Tailor's suggestion. */
  onChangeFields: (fields: TaskFields, fieldsBeforeSuggestion: TaskFields | null) => void;
  onKeepMine: (keptMine: boolean) => void;
  onLaunch: () => void;
}

export function PlanCard(props: Props) {
  const { fields, plan, suggestion, keptMine, fieldsBeforeSuggestion, pricesAsOf, editable, updating } = props;
  const { estimate } = plan;
  // Number boxes that hold something invalid right now ("", "0", "abc"), by name.
  const [invalidBoxes, setInvalidBoxes] = useState<Record<string, boolean>>({});
  const hasInvalidBox = Object.values(invalidBoxes).some(Boolean);
  // Taking or undoing the suggestion uses the last reply, so wait for the newest one.
  const canChoose = editable && !updating;
  // Launch sends `plan`, so it must match what the card shows.
  const canLaunch = canChoose && !hasInvalidBox;
  const overBudget = overBudgetText(estimate);
  const noSuspend = noSuspendText(estimate);
  const budgetShare = budgetShareText(estimate);
  const ids = useId();

  function setBoxValidity(name: string, valid: boolean) {
    setInvalidBoxes((previous) => (previous[name] === !valid ? previous : { ...previous, [name]: !valid }));
  }

  /** A change made by hand. It replaces any suggestion choice made before. */
  function change(changes: Partial<TaskFields>) {
    props.onChangeFields({ ...fields, ...changes }, null);
  }

  return (
    <section className="card">
      <p className="label">Your plan</p>

      {/* The headline: this plan's cost. The key makes it flash each time the number
          changes, so an edit below visibly updates it. */}
      <p className="compare flash" key={dollars(estimate.cost_per_month_usd)}>
        This plan ≈ {dollars(estimate.cost_per_month_usd)} / month <span className="muted">(estimate)</span>
      </p>
      <p className="muted">
        At {runsPerDayText(fields.runs_per_day)}, runtime only: model (token) fees are not included.
        {budgetShare && ` That is ${budgetShare}.`}
        {noSuspend && ` ${noSuspend}`}
      </p>

      {fieldsBeforeSuggestion && (
        <p className="muted">
          Using Tailor's suggestion.{" "}
          <button
            type="button"
            className="link"
            disabled={!canChoose}
            onClick={() => props.onChangeFields(fieldsBeforeSuggestion, null)}
          >
            Switch back to mine
          </button>
        </p>
      )}

      {suggestion && keptMine && (
        <p className="muted">
          You kept your own setup.{" "}
          <button type="button" className="link" disabled={!canChoose} onClick={() => props.onKeepMine(false)}>
            Show Tailor's suggestion
          </button>
        </p>
      )}

      {suggestion && !keptMine && (
        <SuggestionBlock
          plan={plan}
          suggestion={suggestion}
          canChoose={canChoose}
          // Keep the user's own setup from before the FIRST suggestion they took, so
          // "Switch back to mine" always goes back to theirs, not to an earlier suggestion.
          onUse={(suggested) => props.onChangeFields(suggested.fields, fieldsBeforeSuggestion ?? fields)}
          onKeepMine={() => props.onKeepMine(true)}
        />
      )}

      <dl>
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
          </select>{" "}
          <span className="muted">~{plan.run_minutes} min per run (assumed)</span>
        </dd>

        <dt>
          <label htmlFor={`${ids}-usage`}>Lifetime</label>
        </dt>
        <dd>
          <select
            id={`${ids}-usage`}
            value={fields.usage}
            disabled={!editable}
            onChange={(event) => change({ usage: event.target.value as Usage })}
          >
            {Object.entries(USAGE_NAMES).map(([usage, name]) => (
              <option key={usage} value={usage}>
                {name}
              </option>
            ))}
          </select>
          <div className="muted">{lifetimeLabel(fields)}</div>
          {fields.needs_state_is_assumed && (
            <div className="muted">Assumed: it needs nothing kept between runs (files, a login session, a cache).</div>
          )}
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
          />{" "}
          {fields.runs_per_day_is_default && <span className="muted">(assumed, not stated)</span>}
        </dd>

        <dt>
          <label htmlFor={`${ids}-budget`}>Monthly budget (USD)</label>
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

        <dt>Recommended size (estimate)</dt>
        <dd>
          {plan.vcpus} vCPU (fixed by Runta), {plan.memory_mib} MiB memory, {plan.disk_gib} GiB disk{" "}
          <span className="muted">(follows task size)</span>
        </dd>
        <dt>Auto-suspend</dt>
        <dd>
          {describeSuspend(plan.idle_policy)} <span className="muted">(follows lifetime)</span>
        </dd>
        <dt>Auto-shutdown</dt>
        <dd>
          {describeShutdown(plan.auto_shutdown_policy)} <span className="muted">(follows lifetime)</span>
        </dd>
        <dt>Network</dt>
        <dd>Allow only the domains this task needs (recommended; not applied in this prototype)</dd>
        <dt>Estimated cost</dt>
        <dd>
          ≈ {dollars(estimate.cost_per_month_usd)} / month {estimateLabel(pricesAsOf)}
        </dd>
      </dl>

      {/* Red is used only here and for errors. */}
      {overBudget && <p className="warning">{overBudget}</p>}

      <details className="muted">
        <summary>How we estimate</summary>
        <p>
          Assumes about {plan.run_minutes} minutes per run. "No auto-suspend" is the same size running 24 hours a
          day. The estimate assumes a suspended runtime is billed for memory and disk and a shut-down one for disk
          only; this has not been verified with Runta. In this prototype the suspend and shutdown settings are
          applied to the agent; memory and disk are a recommendation used for the estimate.
        </p>
      </details>

      <button type="button" disabled={!canLaunch} onClick={props.onLaunch}>
        Create agent and do a first run
      </button>
      {editable && hasInvalidBox && <p className="muted">Fix the setting marked in red first.</p>}
      <p className="muted">
        In live mode each launch creates one new billable agent in your Runta account. Scheduling is not included
        in this prototype: this does one first run now, and later runs are not scheduled.
      </p>
    </section>
  );
}

interface SuggestionProps {
  plan: Plan;
  suggestion: Suggestion;
  canChoose: boolean;
  onUse: (suggested: Plan) => void;
  onKeepMine: () => void;
}

/** "You asked for … → $A" next to "Tailor suggests … → $B", each change with its reason. */
function SuggestionBlock({ plan, suggestion, canChoose, onUse, onKeepMine }: SuggestionProps) {
  const suggested = suggestion.plan;
  return (
    <div className="suggestion">
      <p className="label">Tailor suggests</p>
      {/* Only when a change can be applied: advice alone (network) has no price to compare. */}
      {suggested && (
        <>
          <p>
            You asked for: {askedForText(plan.fields)} → ≈ {dollars(plan.estimate.cost_per_month_usd)} / month
          </p>
          <p className="compare">
            Tailor suggests: {suggestedText(suggestion.changes)} → ≈ {dollars(suggested.estimate.cost_per_month_usd)}{" "}
            / month
          </p>
        </>
      )}
      <ul>
        {suggestion.changes.map((change) => (
          <li key={change.title}>
            <strong>{change.title}.</strong> Why: {change.why}
          </li>
        ))}
      </ul>
      {suggested && (
        <div className="choices">
          <button type="button" disabled={!canChoose} onClick={() => onUse(suggested)}>
            Use Tailor's suggestion
          </button>
          <button type="button" className="secondary" disabled={!canChoose} onClick={onKeepMine}>
            Keep mine
          </button>
        </div>
      )}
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
