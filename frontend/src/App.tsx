// The whole page. It opens on a MOCK of the Runta dashboard; "+ New runtime" opens
// Tailor, and Tailor's "Exit to dashboard" comes back here. A runtime Tailor creates
// is listed on the dashboard with Tailor's monthly estimate next to it.
//
// Safety note: React puts all text on the page as plain text, never as HTML, so
// nothing the user types or the server returns can run as markup or script.

import { useEffect, useState } from "react";
import { MockDashboard } from "./components/MockDashboard";
import { Tailor } from "./Tailor";
import type { CreatedRuntime } from "./types";

type View = "dashboard" | "tailor";

/**
 * The view lives in the address ("#tailor"), so a reload stays where the user was
 * and the browser's Back button returns to the dashboard. A hash, not a path: the
 * server (and Vercel) only ever serve the one page at "/".
 */
function viewInAddress(): View {
  return window.location.hash === "#tailor" ? "tailor" : "dashboard";
}

export function App() {
  const [view, setViewState] = useState<View>(viewInAddress);
  useEffect(() => {
    const onHashChange = () => setViewState(viewInAddress());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  function setView(next: View) {
    // Changing the hash adds a history entry and fires "hashchange", which sets the view.
    window.location.hash = next === "tailor" ? "tailor" : "";
    setViewState(next);
  }
  // Runtimes created in this session. Kept only in the page: a reload forgets them.
  const [runtimes, setRuntimes] = useState<CreatedRuntime[]>([]);

  // Each time Tailor opens it starts a fresh conversation (it is mounted anew).
  return view === "dashboard" ? (
    <MockDashboard runtimes={runtimes} onNewRuntime={() => setView("tailor")} />
  ) : (
    <Tailor
      onExit={() => setView("dashboard")}
      onCreated={(runtime) => setRuntimes((previous) => [...previous, runtime])}
    />
  );
}
