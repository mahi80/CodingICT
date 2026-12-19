// Every page needs a signed-in, approved user. /api/* is checked again in its route handler.
// /inbound is the one path with no person behind it: its route handlers let nothing through without a sending
// system's own key (app/inbound/documents, files and messages: every route.ts under app/inbound).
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

export const config = { matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"] };
