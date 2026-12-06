// The message box at the bottom of the window, with example tasks above it.

import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

/** Starter tasks. Clicking one only fills the box; nothing is sent until Send. */
const EXAMPLES = [
  { label: "Daily email summary", text: "Summarize my inbox every morning. Budget is $20 a month." },
  {
    label: "Small scraping script",
    text: "Try a small scraping script that checks 50 product pages 3 times a day. Budget is $40 a month.",
  },
  // No budget on purpose: it shows the follow-up question.
  { label: "Clone a big repo and run tests", text: "Clone our big company repo and run the tests every night." },
];

interface Props {
  /** True while we wait for the backend. */
  disabled: boolean;
  /** Examples are shown only before the first message. */
  showExamples: boolean;
  onSend: (text: string) => void;
}

export function Composer({ disabled, showExamples, onSend }: Props) {
  const [text, setText] = useState("");

  // Put the cursor back in the box whenever it becomes usable (page load, and
  // after each reply), so the user can just keep typing.
  const textarea = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!disabled) textarea.current?.focus();
  }, [disabled]);

  function fillWithExample(exampleText: string) {
    setText(exampleText);
    textarea.current?.focus(); // so Enter sends it
  }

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
            <button key={example.label} type="button" className="chip" onClick={() => fillWithExample(example.text)}>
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
