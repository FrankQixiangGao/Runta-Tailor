// The short report for a manager, ready to copy.

import { useState } from "react";

export function ReportCard({ text }: { text: string }) {
  // The note shown next to the button after a click.
  const [copyNote, setCopyNote] = useState("");

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopyNote("Copied.");
    } catch {
      // The browser can refuse clipboard access. The text is still selectable.
      setCopyNote("Could not copy. Please select the text and copy it yourself.");
    }
  }

  return (
    <section className="card">
      <p className="label">Report for your manager</p>
      <textarea rows={13} readOnly value={text} aria-label="Report" />
      <button type="button" onClick={copy}>
        Copy
      </button>
      {copyNote && <span className="muted"> {copyNote}</span>}
    </section>
  );
}
