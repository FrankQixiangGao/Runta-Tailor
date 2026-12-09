// Tailor: the chat that sets up a runtime. It owns the conversation and decides what
// happens on each step. Opened from the (mock) dashboard by "+ New runtime".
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
import type { LaunchChoices } from "./components/LaunchDialog";
import { buildReport } from "./format";
import { clearChat, loadChat, saveChat } from "./savedChat";
import {
  endedLongAgo,
  followLaunch,
  forgetLaunch,
  mayHaveReachedServer,
  rememberLaunch,
  rememberedLaunchId,
  startLaunch,
  stepText,
} from "./launches";
import type { Answer, ChatState, CreatedRuntime, Launch, LaunchResult, Message, NewMessage, Plan, Status, TaskFields } from "./types";

type PlanMessage = Extract<Message, { kind: "plan" }>;

/** A chat with nothing in it yet. */
const EMPTY_CHAT: ChatState = {};

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

interface Props {
  /** Back to the dashboard. */
  onExit: () => void;
  /** A runtime was created: the dashboard lists it with Tailor's estimate. */
  onCreated: (runtime: CreatedRuntime) => void;
}

export function Tailor({ onExit, onCreated }: Props) {
  // The conversation as it was before a reload, if any (savedChat.ts).
  const [saved] = useState(loadChat);
  const [status, setStatus] = useState<Status | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>(saved?.messages ?? []);
  // What the chat knows so far. The backend keeps no conversation, so the page does.
  const [chatState, setChatState] = useState<ChatState>(saved?.chatState ?? EMPTY_CHAT);
  // True while the last question was "what should the agent do?": the example tasks
  // are shown again, so there is something to click.
  const [askingForTask, setAskingForTask] = useState(saved?.askingForTask ?? false);
  // True after "Configure manually", which only explains that it is not built.
  const [manualNoteShown, setManualNoteShown] = useState(false);
  // Shown as the last line of the chat while we wait for the backend. While it is
  // set, the message box and the Launch button are locked, so the conversation and
  // the plan cannot change under a request that is on its way.
  const [busyText, setBusyText] = useState<string | null>(null);
  // Only the newest plan can be launched, and only once: every launch can create a
  // billable agent. (The backend also refuses a second launch while one is running.)
  const [launchablePlanId, setLaunchablePlanId] = useState<number | null>(saved?.launchablePlanId ?? null);
  // True for a few seconds after a successful first run: the celebration.
  const [showConfetti, setShowConfetti] = useState(false);
  const hideConfetti = useCallback(() => setShowConfetti(false), []);
  const nextId = useRef(saved?.nextId ?? 1);
  // True once the greeting has been shown, so it is not repeated.
  const hasGreeted = useRef(saved?.greeted ?? false);
  // Counts plan recomputes, so an older answer that arrives late cannot overwrite a newer one.
  const latestRecompute = useRef(0);
  // One Idempotency-Key per plan card and settings, so pressing Create again for the
  // same plan (after a lost answer) asks for the same launch, never a second agent.
  const launchKeys = useRef(new Map<string, string>(saved?.launchKeys ?? []));
  // The repo link last sent for each plan, shown again if Create is pressed again.
  const [lastRepoUrls, setLastRepoUrls] = useState<Record<number, string>>(saved?.lastRepoUrls ?? {});

  // Keep the conversation in the tab after every change, so a reload brings it back.
  useEffect(() => {
    saveChat({
      messages,
      chatState,
      askingForTask,
      launchablePlanId,
      nextId: nextId.current,
      greeted: hasGreeted.current,
      lastRepoUrls,
      launchKeys: [...launchKeys.current],
    });
  }, [messages, chatState, askingForTask, launchablePlanId, lastRepoUrls]);

  /** Back to the dashboard: the conversation is over, so the next visit starts fresh. */
  function exit() {
    clearChat();
    onExit();
  }
  // True once a launch left running by an earlier visit has been picked up.
  const hasResumed = useRef(false);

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
    // A launch was still running when this page was closed or reloaded: follow it again.
    const runningLaunchId = rememberedLaunchId();
    if (runningLaunchId && !hasResumed.current) {
      hasResumed.current = true;
      void follow(runningLaunchId, undefined, true);
    }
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
          answered: [],
          confirmedAnswered: [],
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

  // Step 1b: the user changes a setting on the plan card, or answers Tailor's
  // suggestion. The backend recomputes the plan and the next suggestion; nothing is created.
  async function recomputePlan(planId: number, fields: TaskFields, answered: Answer[]) {
    const thisRecompute = ++latestRecompute.current;
    // The card shows the new settings at once. Create stays off until the new plan is
    // here, so what is created is what is shown.
    updatePlanMessage(planId, { fields, answered, updating: true });
    try {
      const reply = await api.getPlan(
        fields,
        answered.map((answer) => answer.change.topic),
      );
      if (thisRecompute !== latestRecompute.current) return; // a newer change is on its way
      updatePlanMessage(planId, {
        plan: reply.plan,
        suggestion: reply.suggestion,
        confirmedAnswered: answered,
        updating: false,
      });
    } catch (error) {
      if (thisRecompute !== latestRecompute.current) return;
      // Put the card back to the last state the backend confirmed: that plan is what
      // would be created, and that suggestion is still the open one.
      updatePlanMessage(planId, (now) => ({ fields: now.plan.fields, answered: now.confirmedAnswered, updating: false }));
      addMessage({ kind: "error", text: `Could not update the plan: ${errorText(error)}` });
    }
  }

  /** "Accept" takes the suggested settings; "Keep mine" keeps them. Either way the topic is closed. */
  function handleAnswer(planId: number, accepted: boolean) {
    const card = messages.find((message): message is PlanMessage => message.id === planId && message.kind === "plan");
    if (!card?.suggestion) return;
    const { change, plan: suggestedPlan } = card.suggestion;
    const fields = accepted && suggestedPlan ? suggestedPlan.fields : card.fields;
    void recomputePlan(planId, fields, [...card.answered, { change, accepted }]);
  }

  // Step 2: create the agent and do the first run. The backend does it in the
  // background (one to six minutes in live mode); the page follows its steps.
  async function handleLaunch(planId: number, plan: Plan, { accessCode, repoUrl }: LaunchChoices) {
    setLaunchablePlanId(null); // one plan, one launch
    setBusyText(stepText(null));
    setLastRepoUrls((previous) => ({ ...previous, [planId]: repoUrl ?? "" }));
    // The same repo however it was typed (case, a trailing "/" or ".git"), like the server.
    const repoKey = (repoUrl ?? "").trim().toLowerCase().replace(/\/+$/, "").replace(/\.git$/, "");
    const settings = `${planId}:${JSON.stringify(plan.fields)}:${repoKey}`;
    const key = launchKeys.current.get(settings) ?? crypto.randomUUID();
    launchKeys.current.set(settings, key);
    let started: Launch;
    try {
      started = await startLaunch(() => api.startLaunch(plan.fields, key, accessCode, repoUrl));
    } catch (error) {
      addMessage({
        kind: "error",
        text: mayHaveReachedServer(error)
          ? "Could not reach the server, so it is not clear whether the setup started. " +
            "Press Create again to check: it cannot create a second runtime."
          : errorText(error), // refused before anything started (wrong code, a limit, ...)
      });
      // Either way the same plan may be tried again, with the same key.
      setLaunchablePlanId(planId);
      setBusyText(null);
      void checkStatus(); // a refusal may mean the demo is out of launches
      return;
    }
    rememberLaunch(started.id);
    await follow(started.id, started);
  }

  /**
   * Shows a launch's steps until it ends, then its result. `resumed` is true for a
   * launch picked up after a reload, which is only shown if it ended recently.
   */
  async function follow(id: string, known?: Launch, resumed = false) {
    setBusyText(stepText(known?.step ?? null));
    try {
      const ended = await followLaunch(id, (update) => setBusyText(stepText(update.step)), known);
      forgetLaunch();
      if (resumed && endedLongAgo(ended)) {
        // Found in the browser long after it ended: old news, not a new result.
      } else if (ended.status === "succeeded" && ended.result) {
        addMessage({ kind: "assistant", text: "Your runtime is set up and the first run is done." });
        addMessage({
          kind: "result",
          plan: ended.plan,
          result: ended.result,
          deletesAt: ended.deletes_at,
          repo: ended.repo,
        });
        setShowConfetti(true);
        onCreated({ agentId: ended.result.agent_id, plan: ended.plan });
      } else {
        addMessage({ kind: "error", text: `${ended.error?.message ?? "Setup failed."} To try again, describe the task again.` });
      }
    } catch (error) {
      // An unknown launch is over for good; losing touch is not (a reload picks it up).
      if (error instanceof api.ApiRequestError) {
        forgetLaunch();
        if (resumed) return; // an old id from an earlier visit: nothing to say
      }
      addMessage({ kind: "error", text: errorText(error) });
    } finally {
      setBusyText(null);
      // Re-read the status: on the public demo, a launch uses one of the launches left.
      void checkStatus();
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
        {/* Leaves this onboarding step, back to the (mock) dashboard it was opened from. */}
        {/* Not while a request is running: leaving mid-launch would lose the result. */}
        <button type="button" className="square exit" disabled={isBusy} onClick={exit}>
          Exit to dashboard
        </button>
      </header>

      {/* Shown only in mock mode, so nobody mistakes canned numbers for real ones. */}
      {status?.mock_mode && (
        <p className="banner">
          MOCK MODE: no calls to Runta or Anthropic. Savings numbers are canned from a recorded run on 2026-12-05.
        </p>
      )}

      {/* Only on the public demo: say what is real and what protects it. */}
      {status?.public_demo && (
        <p className="banner">
          PUBLIC DEMO: the chat and the plan are open to everyone. Creating a runtime is real (it runs in Runta), needs
          an access code, and the runtime shuts down after {status.public_demo.shutdown_after_minutes} minutes and is
          deleted after {status.public_demo.delete_after_minutes}.
        </p>
      )}

      <main>
        {!userHasWritten && (
          <div className="welcome">
            <h1>Set up a runtime that fits your budget.</h1>
            {/* The way around Tailor. Manual setup is not part of this prototype, so it only says so. */}
            <p className="muted">
              Prefer to set it up yourself?{" "}
              <button type="button" className="link" onClick={() => setManualNoteShown(true)}>
                Configure manually
              </button>
            </p>
            <p className="muted" role="status">
              {manualNoteShown && "Manual setup is not part of this prototype. Tailor is the way in for now."}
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
            restoredUpTo={saved?.nextId ?? 0}
            busyText={busyText}
            status={status}
            launchablePlanId={isBusy ? null : launchablePlanId}
            onChangeFields={(planId, fields) => {
              const card = messages.find((message): message is PlanMessage => message.id === planId && message.kind === "plan");
              void recomputePlan(planId, fields, card?.answered ?? []);
            }}
            onAnswer={handleAnswer}
            onLaunch={handleLaunch}
            lastRepoUrls={lastRepoUrls}
            onShare={handleShare}
            onBackToDashboard={exit}
          />
        )}
      </main>

      {status?.provider_ready && <Composer disabled={isBusy} showExamples={showExamples} onSend={handleSend} />}
    </>
  );
}
