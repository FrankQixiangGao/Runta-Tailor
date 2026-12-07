/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** The backend's address on the public demo (Cloud Run). Unset locally. */
  readonly VITE_API_BASE_URL?: string;
}
