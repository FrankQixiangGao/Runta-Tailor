// The whole page. It opens on a MOCK of the Runta dashboard; "+ New runtime" opens
// Tailor, and Tailor's "Exit to dashboard" comes back here. A runtime Tailor creates
// is listed on the dashboard with Tailor's monthly estimate next to it.
//
// Safety note: React puts all text on the page as plain text, never as HTML, so
// nothing the user types or the server returns can run as markup or script.

import { useState } from "react";
import { MockDashboard } from "./components/MockDashboard";
import { Tailor } from "./Tailor";
import type { CreatedRuntime } from "./types";

export function App() {
  const [view, setView] = useState<"dashboard" | "tailor">("dashboard");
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
