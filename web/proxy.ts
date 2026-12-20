// Every page needs a signed-in, approved user: this gate sees to that.
//
// It does not run for /api/* (except sign-in itself, /api/auth) nor for /inbound/*: see `config.matcher` below.
// Whenever this gate runs for a request, Next.js first takes the request's body into memory and waits for it to
// end, before any code of ours can answer (web/lib/body.ts). For the paths that take uploads that meant a caller
// with no sign-in and no key could make this service hold megabytes for every request it kept open. Those paths
// answer for themselves, before they read anything:
//   /api/*       app/api/[...path]/route.ts checks the session (401 with no sign-in, 403 before approval);
//   /inbound/*   every route.ts under app/inbound lets nothing through without a sending system's own key.
// No page may live under app/api or app/inbound: it would be outside this gate (ml/tests/test_web_gate.py checks).
import { NextResponse } from "next/server";
import { auth, AUTH_DISABLED } from "@/auth";

const PUBLIC = ["/welcome", "/signin", "/api/auth", "/walkthrough.mp4", "/walkthrough-poster.jpg", "/walkthrough-us.mp4", "/walkthrough-us-poster.jpg", "/nuclei.png", "/inbound"];

export default auth((req) => {
  if (AUTH_DISABLED) return NextResponse.next();
  const p = req.nextUrl.pathname;
  if (PUBLIC.some((x) => p === x || p.startsWith(x + "/"))) return NextResponse.next();
  const s = req.auth;
  if (!s?.user) {
    if (p.startsWith("/api/")) return NextResponse.json({ detail: "sign in required" }, { status: 401 });
    const u = new URL("/welcome", req.url);
    u.searchParams.set("callbackUrl", p);
    return NextResponse.redirect(u);
  }
  if (s.access !== "approved") {
    if (p.startsWith("/api/")) return NextResponse.json({ detail: "awaiting approval" }, { status: 403 });
    if (p !== "/pending") return NextResponse.redirect(new URL("/pending", req.url));
  } else if (p === "/pending") {
    return NextResponse.redirect(new URL("/", req.url));
  }
  if (p.startsWith("/admin") && !s.admin) return NextResponse.redirect(new URL("/", req.url));
  return NextResponse.next();
});

// Everything but static files, /api/ and /inbound/; and sign-in's own addresses, whose forms are small and are
// read whole by the sign-in library (so they stay behind the gate, where Next.js keeps at most GATE_BODY_LIMIT).
export const config = { matcher: ["/((?!_next/static|_next/image|favicon.ico|api/|inbound/).*)", "/api/auth/:path*"] };
