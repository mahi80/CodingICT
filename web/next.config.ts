import type { NextConfig } from "next";

// The browser talks to /api/*; app/api/[...path]/route.ts checks the session and forwards
// to the FastAPI backend with the shared BACKEND_TOKEN.
const config: NextConfig = {
  // Don't write AGENTS.md / upgrade notes into the project on `next dev`.
  agentRules: false,
  experimental: { agentUpgrade: false },
};

export default config;
