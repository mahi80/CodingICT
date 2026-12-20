import "server-only";
import { NextRequest, NextResponse } from "next/server";
import { BACKEND, backendHeaders } from "@/lib/backend";

const KEY = /^Bearer (cik_[a-z0-9][a-z0-9-]{0,59}_[0-9a-f]{12}_[0-9a-f]{48})$/;

/** Ask the API whether it knows this key, before a body is read. A key's shape is public, so the shape alone must
 *  not be enough to have this service read a 12 MB file. The API checks the key again when the body arrives; this
 *  only decides whether we read at all. "known" is also the answer when the API is older than this question
 *  (404, 405): it then decides when the body arrives, as it always has. */
export async function keyKnown(key: string): Promise<"known" | "unknown" | "unreachable"> {
  let r: Response;
  try {
    r = await fetch(`${BACKEND}/inbound/key`, { cache: "no-store", headers: backendHeaders({ "x-integration-key": key }) });
  } catch {
    return "unreachable";
  }
  // A few bytes at most. Read, not cancelled: cancelling the body of a response from fetch never returned here
  // (seen on the built app with Next.js 16.5.2, 20 Dec 2026), and every caller with an unknown key then hung.
  await r.arrayBuffer().catch(() => null);
  if (r.status === 401) return "unknown";
  return r.status >= 500 ? "unreachable" : "known";
}

/** A sending system's GET, passed to the API with its key and nothing else from the caller. `path` is built by the
 *  route from values it has checked; nothing of the caller's address is passed on as it came. */
export async function readResults(req: NextRequest, path: string): Promise<NextResponse> {
  const key = KEY.exec(req.headers.get("authorization") ?? "")?.[1];
  if (!key) return NextResponse.json({ detail: "missing or invalid integration key" }, { status: 401, headers: { "WWW-Authenticate": "Bearer" } });
  let r: Response;
  try {
    r = await fetch(`${BACKEND}${path}`, { cache: "no-store", headers: backendHeaders({ "x-integration-key": key }) });
  } catch {
    return NextResponse.json({ detail: "the coding service is not answering; ask again later" }, { status: 503, headers: { "Retry-After": "30" } });
  }
  const headers: Record<string, string> = { "content-type": "application/json", "cache-control": "no-store" };
  const retry = r.headers.get("retry-after");
  if (retry) headers["retry-after"] = retry;
  return new NextResponse(r.body, { status: r.status, headers });
}
