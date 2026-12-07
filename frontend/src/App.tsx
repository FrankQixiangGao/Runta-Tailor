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
import type { LaunchResult, Message, NewMessage, Plan, QuestionField, Status } from "./types";

/** What the user has told us so far. The backend keeps no conversation, so the page does. */
interface Conversation {
  /** The task as the user described it. */
  description: string;
  /** Replies to follow-up questions, by field. */
  answers: Partial<Record<QuestionField, string>>;
  /** The field the last question asked about, if we are waiting for an answer. */
  pendingField: QuestionField | null;
}

const EMPTY_CONVERSATION: Conversation = { description: "", answers: {}, pendingField: null };

/**
 * Said instead of the full greeting when the user was already greeted and their
 * message still has no clear task in it. Repeating the introduction would feel robotic.
 */
const ASK_FOR_THE_TASK =
  "Happy to help. Tell me a bit more: what should the agent actually do, and roughly how often? One sentence is enough.";

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

export function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [conversation, setConversation] = useState<Conversation>(EMPTY_CONVERSATION);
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

  function addMessage(message: NewMessage): number {
    const id = nextId.current++;
    setMessages((previous) => [...previous, { ...message, id }]);
    return id;
  }

  // Step 0: check for a model provider before asking the user anything.
  async function checkStatus() {
    try {
      setStatus(await api.getStatus());
      setStartError(null);
    } catch (error) {
      setStartError(errorText(error));
    }
  }
  useEffect(() => {
    void checkStatus();
  }, []);

  // Step 1: the user sends a message. It is either a new task description or the
  // answer to the follow-up question we just asked.
  async function handleSend(text: string) {
    const answeredField = conversation.pendingField;
    let next: Conversation;
    if (answeredField) {
      // An answer: keep the task, add this answer to the ones we already have.
      next = { ...conversation, answers: { ...conversation.answers, [answeredField]: text }, pendingField: null };
    } else {
      // A new task: start over, earlier answers no longer apply.
      next = { description: text, answers: {}, pendingField: null };
    }

    addMessage({ kind: "user", text });
    // A new message makes any earlier plan out of date: it can no longer be launched.
    setLaunchablePlanId(null);
    setBusyText("Reading your message…");
    try {
      const reply = await api.sendChat(next.description, next.answers);
      if (reply.greeting !== undefined) {
        // "Hi" or small talk: no task yet, so the next message is read as a new task.
        setConversation(EMPTY_CONVERSATION);
        addMessage({ kind: "assistant", text: hasGreeted.current ? ASK_FOR_THE_TASK : reply.greeting });
        hasGreeted.current = true;
        // Small talk does not replace an earlier plan, so that plan stays launchable.
        setLaunchablePlanId(launchablePlanId);
      } else if (reply.question) {
        // The backend asks about one missing field at a time, each at most once.
        setConversation({ ...next, pendingField: reply.question.field });
        addMessage({ kind: "assistant", text: reply.question.text });
      } else {
        setConversation(next);
        addMessage({
          kind: "assistant",
          text: "Here is a setup that fits. Nothing is created until you press the button. To change it, just describe the task again.",
        });
        setLaunchablePlanId(addMessage({ kind: "plan", plan: reply.plan }));
      }
    } catch (error) {
      // `conversation` was not updated, so a failed answer leaves its question open:
      // the user's next message is still read as the answer, not as a new task.
      const whatNext = answeredField ? " Please send your answer again." : "";
      addMessage({ kind: "error", text: errorText(error) + whatNext });
    } finally {
      setBusyText(null);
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
  const isEmpty = messages.length === 0;

  return (
    <>
      {showConfetti && <Confetti onDone={hideConfetti} />}
      <header className="topbar">
        <span className="brand">Runta Tailor</span>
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
        {isEmpty && (
          <div className="welcome">
            <h1>Set up an agent that fits your budget.</h1>
            <p className="lead">
              Tell me what your agent should do. I will size it, set auto-suspend, and show what it saves.
            </p>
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
            onLaunch={handleLaunch}
            onShare={handleShare}
          />
        )}
      </main>

      {status?.provider_ready && <Composer disabled={isBusy} showExamples={isEmpty} onSend={handleSend} />}
    </>
  );
}
