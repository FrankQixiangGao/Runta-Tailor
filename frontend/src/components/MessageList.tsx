// The conversation: one element per message, in order.
// Assistant turns have the tailor's face and are typed out, user turns sit in a
// bubble, and plans, results and reports are cards.

import { useEffect, useRef } from "react";
import type { LaunchResult, Message, Plan, Status, TaskFields } from "../types";
import { AssistantTurn } from "./AssistantTurn";
import type { LaunchChoices } from "./LaunchDialog";
import { PlanCard } from "./PlanCard";
import { ReportCard } from "./ReportCard";
import { ResultCard } from "./ResultCard";

interface Props {
  messages: Message[];
  /** "Working…" text shown as the last line while we wait for the backend. */
  busyText: string | null;
  status: Status;
  /** The id of the one plan that may be changed and launched right now, if any. */
  launchablePlanId: number | null;
  onChangeFields: (planId: number, fields: TaskFields) => void;
  onAnswer: (planId: number, accepted: boolean) => void;
  /** What the pop-up after Create collected: the access code (public demo) and an optional repo link. */
  onLaunch: (planId: number, plan: Plan, choices: LaunchChoices) => void;
  /** Messages with a smaller id were brought back after a reload (savedChat.ts). */
  restoredUpTo: number;
  /** The repo link last sent for each plan, by plan id. */
  lastRepoUrls: Record<number, string>;
  onShare: (plan: Plan, result: LaunchResult) => void;
  onBackToDashboard: () => void;
}

export function MessageList(props: Props) {
  const { messages, busyText, status, launchablePlanId } = props;
  // Keep the newest message in view, as chat apps do. Only when a message is added
  // or the "working" line changes: editing a plan card must not move the page.
  // A new card (plan, result, report) is tall, so show its top, where the price is;
  // anything else, show the end of the chat.
  const list = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const newestKind = messages[messages.length - 1]?.kind;
    const newestIsCard = newestKind === "plan" || newestKind === "result" || newestKind === "report";
    const cards = list.current?.querySelectorAll(".card");
    const target = newestIsCard && !busyText && cards?.length ? cards[cards.length - 1] : end.current;
    target?.scrollIntoView({ behavior: "smooth", block: newestIsCard && !busyText ? "start" : "end" });
  }, [messages.length, busyText]);

  return (
    <div aria-live="polite" ref={list}>
      {messages.map((message) => {
        switch (message.kind) {
          case "plan":
            return (
              <PlanCard
                key={message.id}
                fields={message.fields}
                plan={message.plan}
                suggestion={message.suggestion}
                answered={message.answered}
                pricesAsOf={status.prices_as_of}
                idleBillingNote={status.idle_billing_note}
                editable={message.id === launchablePlanId}
                updating={message.updating}
                onChangeFields={(fields) => props.onChangeFields(message.id, fields)}
                onAnswer={(accepted) => props.onAnswer(message.id, accepted)}
                publicDemo={status.public_demo}
                mockMode={status.mock_mode}
                lastRepoUrl={props.lastRepoUrls[message.id] ?? ""}
                onLaunch={(choices) => props.onLaunch(message.id, message.plan, choices)}
              />
            );
          case "result":
            return (
              <ResultCard
                key={message.id}
                plan={message.plan}
                result={message.result}
                deletesAt={message.deletesAt}
                repo={message.repo}
                status={status}
                onShare={() => props.onShare(message.plan, message.result)}
                onBackToDashboard={props.onBackToDashboard}
              />
            );
          case "report":
            return <ReportCard key={message.id} text={message.text} />;
          case "assistant":
            // A line from before a reload appears at once instead of being typed again.
            return <AssistantTurn key={message.id} text={message.text} instant={message.id < props.restoredUpTo} />;
          default:
            // "user" or "error": a line of text styled by its kind.
            return (
              <p key={message.id} className={`turn ${message.kind}`}>
                {message.text}
              </p>
            );
        }
      })}
      {busyText && <p className="turn thinking">{busyText}</p>}
      <div ref={end} className="chat-end" />
    </div>
  );
}
