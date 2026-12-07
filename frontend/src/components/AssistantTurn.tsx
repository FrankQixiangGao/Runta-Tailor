// One line from the assistant: the tailor's face on the left, and the text typed
// out quickly, a few characters at a time, instead of appearing all at once.

import { useEffect, useState } from "react";

/** How fast the text appears: this many characters every TICK_MS (about 200 a second). */
const CHARS_PER_TICK = 3;
const TICK_MS = 15;

/** True when the user asked their system for less motion: then the text just appears. */
function prefersReducedMotion(): boolean {
  // `matchMedia` is missing in some test environments, hence the `?.`.
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
}

/** `instant`: show the whole text at once, for a line brought back after a reload. */
export function AssistantTurn({ text, instant = false }: { text: string; instant?: boolean }) {
  // How many characters are visible so far. Starts at 0 once, when the message is
  // added, so older messages are not typed again when the page re-renders.
  const [shownChars, setShownChars] = useState(() => (instant || prefersReducedMotion() ? text.length : 0));
  const isDone = shownChars >= text.length;

  useEffect(() => {
    if (isDone) return;
    const timer = setTimeout(() => setShownChars((count) => count + CHARS_PER_TICK), TICK_MS);
    return () => clearTimeout(timer);
  }, [shownChars, isDone]);

  return (
    // aria-busy asks screen readers to wait for the whole sentence, not read fragments.
    <div className="turn assistant" aria-busy={!isDone}>
      <TailorAvatar />
      <p>
        {text.slice(0, shownChars)}
        {/* The rest is there but invisible, so the line already has its final
            height: the page does not jump or scroll while the text is typed. */}
        {!isDone && <span className="untyped">{text.slice(shownChars)}</span>}
      </p>
    </div>
  );
}

/**
 * A small friendly tailor, drawn here as flat shapes (our own drawing, no image file):
 * brown swept hair, a big smile, a white collared shirt, and a yellow measuring
 * tape round the neck, on a Runta-orange disc.
 */
function TailorAvatar() {
  return (
    <svg className="avatar" viewBox="0 0 48 48" aria-hidden="true">
      {/* The square is cut to a disc by `border-radius` on .avatar in styles.css. */}
      <rect width="48" height="48" fill="#e89239" />
      {/* shirt, neck, collar */}
      <path d="M5 50 Q6 35 24 34 Q42 35 43 50 Z" fill="#fff" />
      <path d="M20 27 h8 v8 q-4 3 -8 0 Z" fill="#e3ab80" />
      <path d="M24 38 L17.5 33 L16.5 40.5 Z M24 38 L30.5 33 L31.5 40.5 Z" fill="#dfe6ec" />
      {/* measuring tape: round the neck, both ends hanging down, with tick marks */}
      <path d="M13.5 50 L16 36 Q24 43 32 36 L34.5 50" fill="none" stroke="#ffd23f" strokeWidth="3.6" />
      <path d="M13.6 41.5h2.4 M13 45h2.4 M32 41.5h2.4 M32.6 45h2.4" stroke="#4a3200" strokeWidth="0.8" />
      {/* ears, head */}
      <circle cx="14.6" cy="21.5" r="2" fill="#e9b88f" />
      <circle cx="33.4" cy="21.5" r="2" fill="#e9b88f" />
      <ellipse cx="24" cy="20" rx="9.2" ry="10.2" fill="#f6cba4" />
      {/* hair, swept to one side */}
      <path d="M14.2 19.5 Q12.5 7 24.5 6.5 Q36.5 6.5 34 19.5 Q33 14 28.5 12.5 Q22 17 14.2 19.5 Z" fill="#6b3f22" />
      {/* dot eyes, big open smile */}
      <circle cx="20.4" cy="20.6" r="1.3" fill="#2b1a10" />
      <circle cx="27.6" cy="20.6" r="1.3" fill="#2b1a10" />
      <path d="M19.4 24 Q24 31 28.6 24 Z" fill="#fff" stroke="#2b1a10" strokeWidth="0.8" strokeLinejoin="round" />
    </svg>
  );
}
