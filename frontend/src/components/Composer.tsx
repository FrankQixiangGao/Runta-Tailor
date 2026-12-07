// The message box at the bottom of the window, with example tasks above it.

import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

/**
 * Starter tasks, the same three Tailor names in its introduction. Clicking one sends
 * it at once. Only the first has a budget: it teaches the user to say it all in one
 * message, and the other two show the follow-up question.
 */
const EXAMPLES = [
  { label: "Small scraping script", text: "Run a small scraping script 3 times a day, budget $40" },
  { label: "Daily inbox summary", text: "Summarize my inbox every morning" },
  { label: "Nightly repo tests", text: "Run our repo's tests every night" },
];

interface Props {
  /** True while we wait for the backend. */
  disabled: boolean;
  /** Before the first message, and when Tailor asks what the agent should do. */
  showExamples: boolean;
  onSend: (text: string) => void;
}

export function Composer({ disabled, showExamples, onSend }: Props) {
  const [text, setText] = useState("");

  // Put the cursor back in the box whenever it becomes usable (page load, and
  // after each reply), so the user can just keep typing.
  const textarea = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    // preventScroll: focusing must not stop the chat's own scroll to the newest message.
    if (!disabled) textarea.current?.focus({ preventScroll: true });
  }, [disabled]);

  function send() {
    const trimmed = text.trim();
    if (trimmed === "" || disabled) return;
    onSend(trimmed);
    setText("");
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    send();
  }

  // Enter sends; Shift+Enter makes a new line, as in most chat apps.
  function handleKeyDown(event: KeyboardEvent) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send();
    }
  }

  return (
    <footer className="composer">
      {showExamples && (
        <div className="examples">
          {EXAMPLES.map((example) => (
            <button key={example.label} type="button" className="chip" disabled={disabled}
              onClick={() => onSend(example.text)}>
              {example.label}
            </button>
          ))}
        </div>
      )}
      <form className="composer-box" onSubmit={handleSubmit}>
        <textarea
          ref={textarea}
          rows={2}
          maxLength={2000}
          value={text}
          disabled={disabled}
          aria-label="Message"
          placeholder="Describe the task, how often it runs, and your monthly budget"
          onChange={(event) => setText(event.target.value)}
          onKeyDown={handleKeyDown}
        />
        <button type="submit" className="send" aria-label="Send" disabled={disabled || text.trim() === ""}>
          ↑
        </button>
      </form>
    </footer>
  );
}
