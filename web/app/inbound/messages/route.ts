// What became of the messages a sending system sent: GET https://<site>/inbound/messages
//   Authorization: Bearer <the key the messages were sent with>      ?limit=1..100   ?before=<received>
// A key reads its own messages and nothing else; the API checks it (ml/codingict/inbound_api.py). Nothing but the
// key and these two numbers is passed on.
import { NextRequest, NextResponse } from "next/server";
import { readResults } from "@/lib/inbound";

export const dynamic = "force-dynamic";

export function GET(req: NextRequest) {
  const q = new URLSearchParams();
  const limit = req.nextUrl.searchParams.get("limit");
  const before = req.nextUrl.searchParams.get("before");
  if (limit !== null) {
    if (!/^\d{1,3}$/.test(limit)) return NextResponse.json({ detail: "limit must be a number from 1 to 100" }, { status: 422 });
    q.set("limit", limit);
  }
  if (before !== null) {
    if (!/^\d{1,12}(\.\d{1,9})?$/.test(before)) return NextResponse.json({ detail: "before must be a received time" }, { status: 422 });
    q.set("before", before);
  }
  const qs = q.toString();
  return readResults(req, `/inbound/messages${qs ? `?${qs}` : ""}`);
}
