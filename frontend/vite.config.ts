import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The Python backend address during development (see ../backend/server.py).
const BACKEND = "http://127.0.0.1:5178";

export default defineConfig({
  plugins: [react()],

  // `npm test`: component tests need a pretend browser (jsdom) to render into.
  test: { environment: "jsdom" },

  // `npm run dev`: Vite serves the page on its own port and passes /api calls on
  // to the Python backend, so the browser only ever talks to one address.
  // changeOrigin stays false so the backend sees the same Host the browser used.
  // Its "is this request from our own page?" check (../backend/api/security.py)
  // compares Host with Origin, and both are then the Vite address.
  server: {
    proxy: {
      "/api": { target: BACKEND, changeOrigin: false },
    },
  },

  // `npm run build`: write the finished page into ../public, which the Python
  // backend serves. The file names are fixed (no hash in them) because the backend
  // sends only an exact list of files.
  build: {
    outDir: "../public",
    emptyOutDir: true,
    rollupOptions: {
      output: {
        entryFileNames: "assets/app.js",
        assetFileNames: "assets/app[extname]",
      },
    },
  },
});
