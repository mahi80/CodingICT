// One message a sending system sent, as it stands now: GET https://<site>/inbound/messages/<id>
//   Authorization: Bearer <the key the message was sent with>
// The id is the "id" of the reply the system got when it sent the message.
import { NextRequest, NextResponse } from "next/server";
import { readResults } from "@/lib/inbound";

export const dynamic = "force-dynamic";

export async function GET(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  if (!/^in-[0-9a-f]{16}$/.test(id)) return NextResponse.json({ detail: "no such message from this key" }, { status: 404 });
  return readResults(req, `/inbound/messages/${id}`);
}
