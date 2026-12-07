// The conversation: one element per message, in order.
// Assistant turns have the tailor's face and are typed out, user turns sit in a
// bubble, and plans, results and reports are cards.

import { useEffect, useRef } from "react";
import type { LaunchResult, Message, Plan, Status } from "../types";
import { AssistantTurn } from "./AssistantTurn";
import { PlanCard } from "./PlanCard";
import { ReportCard } from "./ReportCard";
import { ResultCard } from "./ResultCard";

interface Props {
  messages: Message[];
  /** "Working…" text shown as the last line while we wait for the backend. */
  busyText: string | null;
  status: Status;
  /** The id of the one plan that may be launched right now, if any. */
  launchablePlanId: number | null;
  onLaunch: (plan: Plan) => void;
  onShare: (plan: Plan, result: LaunchResult) => void;
}

export function MessageList({ messages, busyText, status, launchablePlanId, onLaunch, onShare }: Props) {
  // Keep the newest message in view, as chat apps do.
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, busyText]);

  return (
    <div aria-live="polite">
      {messages.map((message) => {
        switch (message.kind) {
          case "plan":
            return (
              <PlanCard
                key={message.id}
                plan={message.plan}
                pricesAsOf={status.prices_as_of}
                canLaunch={message.id === launchablePlanId}
                onLaunch={() => onLaunch(message.plan)}
              />
            );
          case "result":
            return (
              <ResultCard
                key={message.id}
                plan={message.plan}
                result={message.result}
                status={status}
                onShare={() => onShare(message.plan, message.result)}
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
