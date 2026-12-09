// The pop-up after "Create": where the visitor can paste their own GitHub repo for
// the first run, and on the public demo, the access code. Both are checked by the
// server, never here; this window only collects them.

import { useEffect, useId, useState } from "react";
import { createPortal } from "react-dom";

/** What the pop-up collects. Each is left out when not given. */
export interface LaunchChoices {
  accessCode?: string;
  repoUrl?: string;
}

interface Props {
  /** Shown under the title: what pressing Create will do. */
  note: string;
  /** True on the public demo, where creating an agent needs the access code. */
  needsAccessCode: boolean;
  /** The link sent last time for this plan: pressing Create again after a lost answer
   * then asks for the same launch, not a second agent. */
  initialRepoUrl: string;
  onSubmit: (choices: LaunchChoices) => void;
  onCancel: () => void;
}

export function LaunchDialog({ note, needsAccessCode, initialRepoUrl, onSubmit, onCancel }: Props) {
  const [code, setCode] = useState("");
  const [repoUrl, setRepoUrl] = useState(initialRepoUrl);
  const ids = useId();

  // Close the window with Escape.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onCancel]);

  const trimmedCode = code.trim();
  const trimmedRepo = repoUrl.trim();
  const ready = !needsAccessCode || trimmedCode !== "";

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
          if (!ready) return;
          onSubmit({
            accessCode: needsAccessCode ? trimmedCode : undefined,
            repoUrl: trimmedRepo || undefined,
          });
        }}
      >
        <p className="label" id={`${ids}-title`}>
          Create a real runtime
        </p>
        <p className="muted">{note}</p>

        <label className="modal-field" htmlFor={`${ids}-repo`}>
          Your GitHub repo <span className="muted">(optional, public)</span>
        </label>
        <input
          id={`${ids}-repo`}
          autoFocus
          type="text"
          inputMode="url"
          autoComplete="off"
          spellCheck={false}
          placeholder="https://github.com/owner/repo"
          value={repoUrl}
          onChange={(event) => setRepoUrl(event.target.value)}
        />
        <p className="muted modal-hint">
          The first run clones it and summarizes it in three sentences. Leave it empty to run the sample task.
        </p>

        {needsAccessCode && (
          <>
            <label className="modal-field" htmlFor={`${ids}-code`}>
              Access code
            </label>
            <input
              id={`${ids}-code`}
              type="password"
              autoComplete="off"
              value={code}
              onChange={(event) => setCode(event.target.value)}
            />
          </>
        )}

        <div className="modal-buttons">
          <button type="button" className="secondary" onClick={onCancel}>
            Cancel
          </button>
          <button type="submit" disabled={!ready}>
            Create runtime
          </button>
        </div>
      </form>
    </div>,
    document.body,
  );
}
