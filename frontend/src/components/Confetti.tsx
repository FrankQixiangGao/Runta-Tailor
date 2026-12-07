// Full-screen confetti, shown once when the first run succeeds.
// Decoration only: no dependency, just coloured <span>s that fall with a CSS
// animation (see ".confetti" in styles.css). It never blocks clicks, and it is
// hidden for people who asked their system for reduced motion.

import { useEffect, useState } from "react";

const PIECES = 120;
const COLORS = ["#e4572e", "#f3a712", "#29a36a", "#2f80ed", "#9b51e0", "#eb5ea5"];
/** Longest fall (delay + duration, in ms) plus a little slack. Then the pieces are removed. */
const CLEAR_AFTER_MS = 5500;

interface Piece {
  left: string;
  color: string;
  delay: string;
  duration: string;
}

function randomPieces(): Piece[] {
  return Array.from({ length: PIECES }, (_, index) => ({
    left: `${Math.random() * 100}%`,
    // The index is always in range; `?? "gold"` only satisfies the type checker.
    color: COLORS[index % COLORS.length] ?? "gold",
    delay: `${Math.random() * 1.5}s`,
    duration: `${2 + Math.random() * 1.5}s`,
  }));
}

export function Confetti({ onDone }: { onDone: () => void }) {
  // Picked once, so a re-render of the page does not reshuffle pieces in mid-air.
  const [pieces] = useState(randomPieces);

  useEffect(() => {
    const timer = setTimeout(onDone, CLEAR_AFTER_MS);
    return () => clearTimeout(timer);
  }, [onDone]);

  return (
    <div className="confetti" aria-hidden="true">
      {pieces.map((piece, index) => (
        <span
          key={index}
          style={{
            left: piece.left,
            background: piece.color,
            animationDelay: piece.delay,
            animationDuration: piece.duration,
          }}
        />
      ))}
    </div>
  );
}
