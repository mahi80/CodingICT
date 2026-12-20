// The door other systems send documents through: POST https://<site>/inbound/documents
//   Authorization: Bearer <key made on the Connections page>      body: one HL7 v2, FHIR R4 or C-CDA document
// No person is signed in here. The sending system's own key is the credential, and the API checks it
// (ml/codingict/inbound_api.py). This handler only passes the document on, and passes nothing else from the caller:
// no cookie, no user, no other header. It answers nothing useful to a caller without a key.
import { NextRequest, NextResponse } from "next/server";
import { BACKEND, backendHeaders } from "@/lib/backend";
import { slowFetch } from "@/lib/slow";
import { readBody } from "@/lib/body";
import { keyKnown } from "@/lib/inbound";
import { MAX_DOCUMENT } from "@/lib/limits";

export const dynamic = "force-dynamic";

const KEY = /^Bearer (cik_[a-z0-9][a-z0-9-]{0,59}_[0-9a-f]{12}_[0-9a-f]{48})$/;
const FORMATS = new Set(["fhir", "hl7v2", "ccda"]);
const REFUSED = { detail: "missing or invalid integration key" };

export async function POST(req: NextRequest) {
  const key = KEY.exec(req.headers.get("authorization") ?? "")?.[1];
  if (!key) return NextResponse.json(REFUSED, { status: 401, headers: { "WWW-Authenticate": "Bearer" } });
  const format = req.nextUrl.searchParams.get("format");
  if (format && !FORMATS.has(format)) return NextResponse.json({ detail: "format must be one of ccda, fhir, hl7v2" }, { status: 422 });
  // Nothing is read for a key the API does not know: a key's shape alone is public.
  const known = await keyKnown(key);
  if (known === "unknown") return NextResponse.json(REFUSED, { status: 401, headers: { "WWW-Authenticate": "Bearer" } });
  if (known === "unreachable") return NextResponse.json({ detail: "the coding service is not answering; send it again later" }, { status: 503, headers: { "Retry-After": "30" } });
  // Stops reading as soon as the document is too large (lib/body.ts).
  const read = await readBody(req, MAX_DOCUMENT, "document is larger than 2 MB");
  if (!read.ok) return NextResponse.json({ detail: read.detail }, { status: read.status });
  const body = read.bytes;
  let r: Response;
  try {
    r = await slowFetch(`${BACKEND}/inbound/documents${format ? `?format=${format}` : ""}`, {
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
