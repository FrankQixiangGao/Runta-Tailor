// Public demo only: the pop-up that asks for the access code after "Create" is clicked.
// The code is checked by the server, never here; this window only collects it.

import { useEffect, useId, useState } from "react";
import { createPortal } from "react-dom";

interface Props {
  /** Shown under the title: what pressing Create will do. */
  note: string;
  onSubmit: (accessCode: string) => void;
  onCancel: () => void;
}

export function AccessCodeDialog({ note, onSubmit, onCancel }: Props) {
  const [code, setCode] = useState("");
  const ids = useId();

  // Close the window with Escape.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onCancel]);

  const trimmed = code.trim();

  // Drawn at the end of <body>, not inside the plan card: the card's pop-in
  // animation would otherwise pin this "fixed" window to the card instead of the screen.
  return createPortal(
    // Clicking the dark area around the window cancels, like most pop-ups.
    <div className="modal-backdrop" onClick={onCancel}>
      <form
        className="modal card"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${ids}-title`}
        onClick={(event) => event.stopPropagation()}
        onSubmit={(event) => {
          event.preventDefault();
          if (trimmed) onSubmit(trimmed);
        }}
      >
        <p className="label" id={`${ids}-title`}>
          Create a real agent
        </p>
        <p className="muted">{note}</p>
        <input
          autoFocus
          type="password"
          autoComplete="off"
          aria-label="Access code"
          placeholder="Access code"
          value={code}
          onChange={(event) => setCode(event.target.value)}
        />
        <div className="modal-buttons">
          <button type="button" className="secondary" onClick={onCancel}>
            Cancel
          </button>
          <button type="submit" disabled={!trimmed}>
            Create agent
          </button>
        </div>
      </form>
    </div>,
    document.body,
  );
}
