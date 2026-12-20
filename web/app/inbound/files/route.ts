// The door other systems send scans and files through: POST https://<site>/inbound/files
//   Authorization: Bearer <key made on the Connections page>      body: the file itself (PDF, image, Word, text)
//   X-File-Name: <its name>                                       optional; percent-encode anything outside ASCII
// Clinical documents sent as messages (HL7 v2, FHIR, C-CDA) go to /inbound/documents instead.
// No person is signed in here. The sending system's own key is the credential, and the API checks it
// (ml/codingict/inbound_api.py). This handler only passes the file and its name on, and passes nothing else from the
// caller: no cookie, no user, no other header. It answers nothing useful to a caller without a key.
import { NextRequest, NextResponse } from "next/server";
import { BACKEND, backendHeaders } from "@/lib/backend";
import { slowFetch } from "@/lib/slow";
import { readBody } from "@/lib/body";
import { keyKnown } from "@/lib/inbound";
import { MAX_FILE } from "@/lib/limits";

export const dynamic = "force-dynamic";

const KEY = /^Bearer (cik_[a-z0-9][a-z0-9-]{0,59}_[0-9a-f]{12}_[0-9a-f]{48})$/;
const REFUSED = { detail: "missing or invalid integration key" };
const NAME_HEADER_MAX = 2000;   // of the header as sent; the API keeps a name of at most 200 characters

/** The file's name as one ASCII header value for the API, or null when the header is too long to be a name. */
function fileName(raw: string | null): string | null {
  if (!raw) return "";
  if (raw.length > NAME_HEADER_MAX) return null;
  let name = raw;
  try { name = decodeURIComponent(raw); } catch { /* not percent-encoded: taken as it is */ }
  if (name === raw && /[\u0080-\u00ff]/.test(raw)) {
    // A name sent as plain UTF-8 reaches us one byte per character. Put it back together when it is valid UTF-8.
    const utf8 = Buffer.from(raw, "latin1").toString("utf8");
    if (!utf8.includes("\ufffd")) name = utf8;
  }
  return encodeURIComponent(name);
}

export async function POST(req: NextRequest) {
  const key = KEY.exec(req.headers.get("authorization") ?? "")?.[1];
  if (!key) return NextResponse.json(REFUSED, { status: 401, headers: { "WWW-Authenticate": "Bearer" } });
  const name = fileName(req.headers.get("x-file-name"));
  if (name === null) return NextResponse.json({ detail: "the X-File-Name header is too long to be a file name" }, { status: 422 });
  // Nothing is read for a key the API does not know: a key's shape alone is public.
  const known = await keyKnown(key);
  if (known === "unknown") return NextResponse.json(REFUSED, { status: 401, headers: { "WWW-Authenticate": "Bearer" } });
  if (known === "unreachable") return NextResponse.json({ detail: "the service is not answering; send it again later" }, { status: 503, headers: { "Retry-After": "30" } });
  // Stops reading as soon as the file is too large (lib/body.ts).
  const read = await readBody(req, MAX_FILE, "file is larger than 12 MB");
  if (!read.ok) return NextResponse.json({ detail: read.detail }, { status: read.status });
  let r: Response;
  try {
    r = await slowFetch(`${BACKEND}/inbound/files`, {
      method: "POST", cache: "no-store", body: read.bytes as BodyInit,
      headers: backendHeaders({ "x-integration-key": key, "content-type": "application/octet-stream", ...(name ? { "x-file-name": name } : {}) }),
    });
  } catch {
    return NextResponse.json({ detail: "the service is not answering; send it again later" }, { status: 503, headers: { "Retry-After": "30" } });
  }
  const headers: Record<string, string> = { "content-type": "application/json", "cache-control": "no-store" };
  const retry = r.headers.get("retry-after");
  if (retry) headers["retry-after"] = retry;
  return new NextResponse(r.body, { status: r.status, headers });
}

export function GET() {
  return NextResponse.json({ detail: "POST a file here with your integration key" }, { status: 405, headers: { Allow: "POST" } });
}
