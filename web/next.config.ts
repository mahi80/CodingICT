import type { NextConfig } from "next";
import { GATE_BODY_LIMIT } from "./lib/limits";

// The browser talks to /api/*; app/api/[...path]/route.ts checks the session and forwards
// to the FastAPI backend with the shared BACKEND_TOKEN.
const config: NextConfig = {
  // Don't write AGENTS.md / upgrade notes into the project on `next dev`.
  agentRules: false,
  experimental: {
    agentUpgrade: false,
    // For a path behind the gate (proxy.ts), Next.js takes the request body into memory before any of our code
    // runs, keeps only this much of it, and passes the request on as if that were all. Its default is 10 MB for
    // every request, sign-in or none. Only pages and sign-in are behind the gate, and their forms are small; the
    // paths that take uploads are outside it and read their bodies themselves, with their own limits (lib/body.ts).
    proxyClientMaxBodySize: GATE_BODY_LIMIT,
  },
};

export default config;
