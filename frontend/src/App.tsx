// The whole page: it owns the conversation and decides what happens on each step.
// The components under ./components only draw what they are given.
//
// Safety note: React puts all text on the page as plain text, never as HTML, so
// nothing the user types or the server returns can run as markup or script.

import { useCallback, useEffect, useRef, useState } from "react";
import * as api from "./api";
import { Composer } from "./components/Composer";
import { Confetti } from "./components/Confetti";
import { MessageList } from "./components/MessageList";
import { ProviderMissing } from "./components/ProviderMissing";
import { buildReport } from "./format";
import type { ChatState, LaunchResult, Message, NewMessage, Plan, Status, TaskFields } from "./types";

type PlanMessage = Extract<Message, { kind: "plan" }>;

/** A chat with nothing in it yet. */
const EMPTY_CHAT: ChatState = {};

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

export function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  // What the chat knows so far. The backend keeps no conversation, so the page does.
  const [chatState, setChatState] = useState<ChatState>(EMPTY_CHAT);
  // True while the last question was "what should the agent do?": the example tasks
  // are shown again, so there is something to click.
  const [askingForTask, setAskingForTask] = useState(false);
  // Shown as the last line of the chat while we wait for the backend. While it is
  // set, the message box and the Launch button are locked, so the conversation and
  // the plan cannot change under a request that is on its way.
  const [busyText, setBusyText] = useState<string | null>(null);
  // Only the newest plan can be launched, and only once: every launch can create a
  // billable agent. (The backend also refuses a second launch while one is running.)
  const [launchablePlanId, setLaunchablePlanId] = useState<number | null>(null);
  // True for a few seconds after a successful first run: the celebration.
  const [showConfetti, setShowConfetti] = useState(false);
  const hideConfetti = useCallback(() => setShowConfetti(false), []);
  const nextId = useRef(1);
  // True once the greeting has been shown, so it is not repeated.
  const hasGreeted = useRef(false);
  // Counts plan recomputes, so an older answer that arrives late cannot overwrite a newer one.
  const latestRecompute = useRef(0);

  function addMessage(message: NewMessage): number {
    const id = nextId.current++;
    setMessages((previous) => [...previous, { ...message, id }]);
    return id;
  }

  /** Changes one plan card. `changes` may be a function of the card as it is now. */
  function updatePlanMessage(id: number, changes: Partial<PlanMessage> | ((now: PlanMessage) => Partial<PlanMessage>)) {
    setMessages((previous) =>
      previous.map((message) => {
        if (message.id !== id || message.kind !== "plan") return message;
        return { ...message, ...(typeof changes === "function" ? changes(message) : changes) };
      }),
    );
  }

  // Step 0: check for a model provider before asking the user anything. If there is
  // one, Tailor introduces itself, so the user is greeted before they type.
  async function checkStatus() {
    try {
      const newStatus = await api.getStatus();
      setStatus(newStatus);
      setStartError(null);
      // `greeting` is missing from an older backend: then there is simply no introduction.
      if (newStatus.provider_ready && newStatus.greeting && !hasGreeted.current) {
        hasGreeted.current = true;
        addMessage({ kind: "assistant", text: newStatus.greeting });
      }
    } catch (error) {
      setStartError(errorText(error));
    }
  }
  useEffect(() => {
    void checkStatus();
  }, []);

  // Step 1: the user sends a message. The backend reads it for the task, the
  // frequency and the budget, adds them to what it knew, and asks for what is
  // still missing, or answers with the plan.
  async function handleSend(text: string) {
    addMessage({ kind: "user", text });
    setBusyText("Reading your message…");
    try {
      const reply = await api.sendChat(text, chatState);
      setChatState(reply.state);
      setAskingForTask(reply.question?.slot === "task");
      if (reply.question) {
        addMessage({ kind: "assistant", text: reply.question.text });
      } else {
        addMessage({ kind: "assistant", text: reply.text });
        const planId = addMessage({
          kind: "plan",
          fields: reply.plan.fields,
          plan: reply.plan,
          suggestion: reply.suggestion ?? null, // an older backend sends no suggestion
          keptMine: false,
          fieldsBeforeSuggestion: null,
          updating: false,
        });
        // Only the newest plan can be changed and launched.
        setLaunchablePlanId(planId);
      }
    } catch (error) {
      // `chatState` was not updated, so nothing the user said before is lost.
      addMessage({ kind: "error", text: `${errorText(error)} Please send it again.` });
    } finally {
      setBusyText(null);
    }
  }

  // Step 1b: the user changes a setting on the plan card, or takes or undoes Tailor's
  // suggestion. The backend recomputes the plan and the suggestion; nothing is created.
  async function handleChangeFields(planId: number, fields: TaskFields, fieldsBeforeSuggestion: TaskFields | null) {
    const thisRecompute = ++latestRecompute.current;
    // The card shows the new settings at once. Launch stays off until the new plan is
    // here, so what launches is what is shown.
    updatePlanMessage(planId, { fields, updating: true, keptMine: false, fieldsBeforeSuggestion });
    try {
      const reply = await api.getPlan(fields);
      if (thisRecompute !== latestRecompute.current) return; // a newer change is on its way
      updatePlanMessage(planId, { plan: reply.plan, suggestion: reply.suggestion, updating: false });
    } catch (error) {
      if (thisRecompute !== latestRecompute.current) return;
      // Put the settings back to the last plan that was computed, which is what would launch.
      updatePlanMessage(planId, (now) => ({ fields: now.plan.fields, updating: false }));
      addMessage({ kind: "error", text: `Could not update the plan: ${errorText(error)}` });
    }
  }

  // Step 2: create the agent and do the first run. Slow in live mode.
  async function handleLaunch(plan: Plan) {
    setLaunchablePlanId(null); // one plan, one launch, whether it works or not
    setBusyText(
      "Working… creating the agent, applying the policies and doing one sample run. " +
        "In live mode this usually takes one to two minutes, and up to about six. Please keep this page open.",
    );
    try {
      const launched = await api.launch(plan.fields);
      addMessage({ kind: "assistant", text: "Your agent is set up and the first run is done." });
      addMessage({ kind: "result", plan: launched.plan, result: launched.result });
      setShowConfetti(true);
    } catch (error) {
      addMessage({ kind: "error", text: `${errorText(error)} To try again, describe the task again.` });
    } finally {
      setBusyText(null);
    }
  }

  // Step 3: "Share with your manager" adds a short report to the chat.
  function handleShare(plan: Plan, result: LaunchResult) {
    if (!status) return;
    addMessage({ kind: "report", text: buildReport(plan, result, status.prices_as_of, status.mock_mode) });
  }

  const isBusy = busyText !== null;
  // The welcome title stays until the user writes something; the example tasks too,
  // and they come back whenever Tailor asks what the agent should do.
  const userHasWritten = messages.some((message) => message.kind === "user");
  const showExamples = !userHasWritten || askingForTask;

  return (
    <>
      {showConfetti && <Confetti onDone={hideConfetti} />}
      <header className="topbar">
        <span className="brand">
          <span className="wordmark">RUNTA</span> Tailor
        </span>
        <span className="pill">
          <span className="pill-tag">Prototype</span> A step inside Runta onboarding
        </span>
        {/* Leaves this onboarding step. The address comes from the backend's settings. */}
        {status && (
          <a className="exit" href={status.dashboard_url}>
            Exit to dashboard
          </a>
        )}
      </header>

      {/* Shown only in mock mode, so nobody mistakes canned numbers for real ones. */}
      {status?.mock_mode && (
        <p className="banner">
          MOCK MODE: no calls to Runta or Anthropic. Savings numbers are canned from a recorded run on 2026-12-05.
        </p>
      )}

      <main>
        {!userHasWritten && (
          <div className="welcome">
            <h1>Set up an agent that fits your budget.</h1>
          </div>
        )}

        {startError && <p className="turn error">{startError}</p>}

        {/* The tool cannot create a model provider, so stop here if there is none. */}
        {status && !status.provider_ready && (
          <ProviderMissing dashboardUrl={status.dashboard_url} onRecheck={checkStatus} />
        )}

        {status && (
          <MessageList
            messages={messages}
            busyText={busyText}
            status={status}
            launchablePlanId={isBusy ? null : launchablePlanId}
            onChangeFields={handleChangeFields}
            onKeepMine={(planId, keptMine) => updatePlanMessage(planId, { keptMine })}
            onLaunch={handleLaunch}
            onShare={handleShare}
          />
        )}
      </main>

      {status?.provider_ready && <Composer disabled={isBusy} showExamples={showExamples} onSend={handleSend} />}
    </>
  );
}
