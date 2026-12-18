// Authenticated proxy to the FastAPI backend. The browser never talks to FastAPI directly:
// this handler checks the session, then forwards with the shared BACKEND_TOKEN and the
// signed-in user's email (which the backend uses for admin-only endpoints).
import { NextRequest, NextResponse } from "next/server";
import { auth, AUTH_DISABLED } from "@/auth";
import { BACKEND, backendHeaders } from "@/lib/backend";
import { readBody } from "@/lib/body";
import { FILE_NAME_HEADER, MAX_UPLOAD } from "@/lib/limits";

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

  // Uploads: an oversize body is refused, before it is read when its length is declared. The limit is far enough
  // below what Next.js keeps of a body that a file which lost its end on the way is refused too (lib/body.ts).
  let body: BodyInit | undefined;
  if (!["GET", "HEAD"].includes(req.method)) {
    const read = await readBody(req, MAX_UPLOAD, "The file is too large.");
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
  const r = await fetch(url, { method: req.method, headers, body, cache: "no-store" });
  return new NextResponse(r.body, {
    status: r.status,
    headers: { "content-type": r.headers.get("content-type") ?? "application/json" },
  });
}

export { forward as GET, forward as POST, forward as PUT, forward as DELETE, forward as PATCH };
