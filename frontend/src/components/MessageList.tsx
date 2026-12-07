// The conversation: one element per message, in order.
// Assistant turns have the tailor's face and are typed out, user turns sit in a
// bubble, and plans, results and reports are cards.

import { useEffect, useRef } from "react";
import type { LaunchResult, Message, Plan, Status, TaskFields } from "../types";
import { AssistantTurn } from "./AssistantTurn";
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
  onChangeFields: (planId: number, fields: TaskFields, fieldsBeforeSuggestion: TaskFields | null) => void;
  onKeepMine: (planId: number, keptMine: boolean) => void;
  onLaunch: (plan: Plan) => void;
  onShare: (plan: Plan, result: LaunchResult) => void;
}

export function MessageList(props: Props) {
  const { messages, busyText, status, launchablePlanId } = props;
  // Keep the newest message in view, as chat apps do. Only when a message is added
  // or the "working" line changes: editing a plan card must not move the page.
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, busyText]);

  return (
    <div aria-live="polite">
      {messages.map((message) => {
        switch (message.kind) {
          case "plan":
            return (
              <PlanCard
                key={message.id}
                fields={message.fields}
                plan={message.plan}
                suggestion={message.suggestion}
                keptMine={message.keptMine}
                fieldsBeforeSuggestion={message.fieldsBeforeSuggestion}
                pricesAsOf={status.prices_as_of}
                editable={message.id === launchablePlanId}
                updating={message.updating}
                onChangeFields={(fields, before) => props.onChangeFields(message.id, fields, before)}
                onKeepMine={(keptMine) => props.onKeepMine(message.id, keptMine)}
                onLaunch={() => props.onLaunch(message.plan)}
              />
            );
          case "result":
            return (
              <ResultCard
                key={message.id}
                plan={message.plan}
                result={message.result}
                status={status}
                onShare={() => props.onShare(message.plan, message.result)}
              />
            );
          case "report":
            return <ReportCard key={message.id} text={message.text} />;
          case "assistant":
            return <AssistantTurn key={message.id} text={message.text} />;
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
