// The door other systems send documents through: POST https://<site>/inbound/documents
//   Authorization: Bearer <key made on the Connections page>      body: one HL7 v2, FHIR R4 or C-CDA document
// No person is signed in here. The sending system's own key is the credential, and the API checks it
// (ml/codingict/inbound_api.py). This handler only passes the document on, and passes nothing else from the caller:
// no cookie, no user, no other header. It answers nothing useful to a caller without a key.
import { NextRequest, NextResponse } from "next/server";
import { BACKEND, backendHeaders } from "@/lib/backend";

export const dynamic = "force-dynamic";

const KEY = /^Bearer (cik_[a-z0-9][a-z0-9-]{0,59}_[0-9a-f]{12}_[0-9a-f]{48})$/;
const MAX = 2_000_000;
const FORMATS = new Set(["fhir", "hl7v2", "ccda"]);
const REFUSED = { detail: "missing or invalid integration key" };
const TOO_LARGE = { detail: "document is larger than 2 MB" };

/** The body, or null when it is larger than `max`. Stops reading as soon as it is too large. */
async function capped(req: NextRequest, max: number): Promise<Uint8Array | null> {
  const reader = req.body?.getReader();
  if (!reader) return new Uint8Array();
  const chunks: Uint8Array[] = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > max) { await reader.cancel().catch(() => null); return null; }
    chunks.push(value);
  }
  const out = new Uint8Array(n);
  let at = 0;
  for (const c of chunks) { out.set(c, at); at += c.byteLength; }
  return out;
}

export async function POST(req: NextRequest) {
  const key = KEY.exec(req.headers.get("authorization") ?? "")?.[1];
  if (!key) return NextResponse.json(REFUSED, { status: 401, headers: { "WWW-Authenticate": "Bearer" } });
  if (Number(req.headers.get("content-length") ?? 0) > MAX) return NextResponse.json(TOO_LARGE, { status: 413 });
  const body = await capped(req, MAX);
  if (body === null) return NextResponse.json(TOO_LARGE, { status: 413 });
  const format = req.nextUrl.searchParams.get("format");
  if (format && !FORMATS.has(format)) return NextResponse.json({ detail: "format must be one of ccda, fhir, hl7v2" }, { status: 422 });
  let r: Response;
  try {
    r = await fetch(`${BACKEND}/inbound/documents${format ? `?format=${format}` : ""}`, {
      method: "POST", cache: "no-store", body: body as BodyInit,
      headers: backendHeaders({ "x-integration-key": key, "content-type": "application/octet-stream" }),
    });
  } catch {
    return NextResponse.json({ detail: "the coding service is not answering; send it again later" }, { status: 503, headers: { "Retry-After": "30" } });
  }
  const headers: Record<string, string> = { "content-type": "application/json", "cache-control": "no-store" };
  const retry = r.headers.get("retry-after");
  if (retry) headers["retry-after"] = retry;
  return new NextResponse(r.body, { status: r.status, headers });
}

export function GET() {
  return NextResponse.json({ detail: "POST a document here with your integration key" }, { status: 405, headers: { Allow: "POST" } });
}
