// Authenticated proxy to the FastAPI backend. The browser never talks to FastAPI directly:
// this handler checks the session, then forwards with the shared BACKEND_TOKEN and the
// signed-in user's email (which the backend uses for admin-only endpoints).
//
// The gate (proxy.ts) does not run for /api: this handler is the only check there is, and it makes it before it
// reads anything of the request's body. The session comes from the sign-in library's own wrapper (`auth(...)` at
// the foot of this file), which also renews the session cookie on the answer, as the gate did when it still ran
// for these addresses.
import type { Session } from "next-auth";
import { NextRequest, NextResponse } from "next/server";
import { auth, AUTH_DISABLED } from "@/auth";
import { BACKEND, backendHeaders } from "@/lib/backend";
import { readBody } from "@/lib/body";
import { FILE_NAME_HEADER, MAX_BUNDLE, MAX_UPLOAD } from "@/lib/limits";
import { isSlow, slowFetch } from "@/lib/slow";

type Ctx = { params: Promise<{ path: string[] }> };

async function forward(req: NextRequest, ctx: Ctx, session: Session | null) {
  const { path } = await ctx.params;
  let email = "";
  if (!AUTH_DISABLED) {
    if (!session?.user?.email) return NextResponse.json({ detail: "sign in required" }, { status: 401 });
    if (session.access !== "approved") return NextResponse.json({ detail: "awaiting approval" }, { status: 403 });
    email = session.user.email;
  }
  // Sign-in bookkeeping is only reachable from the server-side auth code, except the admin views.
  let target = path.map(encodeURIComponent).join("/");
  if (path[0] === "auth") return NextResponse.json({ detail: "not found" }, { status: 404 });
  if (path[0] === "admin" && path[1] === "users") target = ["auth", "users", ...path.slice(2).map(encodeURIComponent)].join("/");
  if (path[0] === "admin" && path[1] === "pending-count") target = "auth/pending-count";

  // Uploads: an oversize body is refused, before it is read when its length is declared. The limit is far enough
  // below what Next.js keeps of a body that a file which lost its end on the way is refused too (lib/body.ts).
  let body: BodyInit | undefined;
  if (!["GET", "HEAD"].includes(req.method)) {
    const limit = target === "ingest/bundle" ? MAX_BUNDLE : MAX_UPLOAD;      // a patient's whole zip, or one file
    const read = await readBody(req, limit, "The file is too large.");
    if (!read.ok) return NextResponse.json({ detail: read.detail }, { status: read.status });
    body = read.bytes as BodyInit;
  }

  const url = `${BACKEND}/${target}${req.nextUrl.search}`;
  const headers = backendHeaders({ "x-user-email": email });
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;
  // An upload names its file in this header (percent-encoded ASCII), so that the name is in no address.
  const fileName = req.headers.get(FILE_NAME_HEADER);
  if (fileName && fileName.length <= 2000 && /^[\x21-\x7e]+$/.test(fileName)) headers["x-file-name"] = fileName;
  const init = { method: req.method, headers, body, cache: "no-store" as const };
  const r = isSlow(req.method, target) ? await slowFetch(url, init) : await fetch(url, init);
  return new NextResponse(r.body, {
    status: r.status,
    headers: { "content-type": r.headers.get("content-type") ?? "application/json" },
  });
}

// With sign-in switched off (local development only) there is no session to read.
const handler = AUTH_DISABLED
  ? (req: NextRequest, ctx: Ctx) => forward(req, ctx, null)
  : (auth((req, ctx) => forward(req, ctx as Ctx, req.auth)) as unknown as (req: NextRequest, ctx: Ctx) => Promise<Response>);

export { handler as GET, handler as POST, handler as PUT, handler as DELETE, handler as PATCH };
