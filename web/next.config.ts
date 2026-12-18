import type { NextConfig } from "next";
import { PROXY_BODY_LIMIT } from "./lib/limits";

// The browser talks to /api/*; app/api/[...path]/route.ts checks the session and forwards
// to the FastAPI backend with the shared BACKEND_TOKEN.
const config: NextConfig = {
  // Don't write AGENTS.md / upgrade notes into the project on `next dev`.
  agentRules: false,
  experimental: {
    agentUpgrade: false,
    // Next.js keeps only this much of a request body and passes the request on as if that were all of it. Its
    // default is 10 MB, below the 12 MB an upload may be, so a larger file used to reach the API with its end
    // missing. The routes that pass a body on accept less than this, so a body that was cut is refused (lib/body.ts).
    proxyClientMaxBodySize: PROXY_BODY_LIMIT,
  },
};

export default config;
