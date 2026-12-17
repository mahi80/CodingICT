// Authenticated proxy to the FastAPI backend. The browser never talks to FastAPI directly:
// this handler checks the session, then forwards with the shared BACKEND_TOKEN and the
// signed-in user's email (which the backend uses for admin-only endpoints).
import { NextRequest, NextResponse } from "next/server";
import { auth, AUTH_DISABLED } from "@/auth";
import { BACKEND, backendHeaders } from "@/lib/backend";

async function forward(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  let email = "";
  if (!AUTH_DISABLED) {
    const session = await auth();
    if (!session?.user?.email) return NextResponse.json({ detail: "sign in required" }, { status: 401 });
    if (session.access !== "approved") return NextResponse.json({ detail: "awaiting approval" }, { status: 403 });
    email = session.user.email;
  }
  // Sign-in bookkeeping is only reachable from the server-side auth code, except the admin views.
  let target = path.map(encodeURIComponent).join("/");
  if (path[0] === "auth") return NextResponse.json({ detail: "not found" }, { status: 404 });
  if (path[0] === "admin" && path[1] === "users") target = ["auth", "users", ...path.slice(2).map(encodeURIComponent)].join("/");
  if (path[0] === "admin" && path[1] === "pending-count") target = "auth/pending-count";

  // Uploads: refuse oversize bodies here, before buffering them.
  const declared = Number(req.headers.get("content-length") ?? 0);
  if (declared > 13 * 1024 * 1024) return NextResponse.json({ detail: "The file is too large." }, { status: 413 });

  const url = `${BACKEND}/${target}${req.nextUrl.search}`;
  const headers = backendHeaders({ "x-user-email": email });
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;
  const body = ["GET", "HEAD"].includes(req.method) ? undefined : await req.arrayBuffer();
  const r = await fetch(url, { method: req.method, headers, body, cache: "no-store" });
  return new NextResponse(r.body, {
    status: r.status,
    headers: { "content-type": r.headers.get("content-type") ?? "application/json" },
  });
}

export { forward as GET, forward as POST, forward as PUT, forward as DELETE, forward as PATCH };
