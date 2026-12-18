// Reading a request body that is about to be passed on to the API.
//
// Next.js keeps only the first PROXY_BODY_LIMIT bytes of a request body (experimental.proxyClientMaxBodySize in
// next.config.ts). It drops the rest without an error and rewrites Content-Length to what it kept, so a route cannot
// see from the request that the end is missing. A file passed on like that has lost its end: a scan is then refused
// as damaged, and a text file is read short without a word.
//
// So every route that passes a body on reads it with readBody, and readBody accepts at most `max` bytes, where
// `max` is at least CUT_SLACK below PROXY_BODY_LIMIT. Next.js cuts on a network chunk, so what is left of a cut
// body is less than one chunk short of PROXY_BODY_LIMIT (chunks are 64 KB or less; CUT_SLACK is 1 MB). A cut body
// is therefore always longer than `max` and is refused as too large, and a body of `max` bytes or fewer was never
// cut. scripts/smoke_web.py checks both on the built app.
import "server-only";
import { PROXY_BODY_LIMIT } from "./limits";

const CUT_SLACK = 1024 * 1024;

export type Body = { ok: true; bytes: Uint8Array } | { ok: false; status: 400 | 413; detail: string };

/** The whole body when it is `max` bytes or fewer. Stops reading as soon as it is larger. */
export async function readBody(req: Request, max: number, tooLarge: string): Promise<Body> {
  if (max > PROXY_BODY_LIMIT - CUT_SLACK) throw new Error("readBody: max is too close to PROXY_BODY_LIMIT (lib/limits.ts)");
  if (Number(req.headers.get("content-length") ?? 0) > max) return { ok: false, status: 413, detail: tooLarge };
  const chunks: Uint8Array[] = [];
  let n = 0;
  const reader = req.body?.getReader();
  if (reader) {
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        n += value.byteLength;
        if (n > max) {
          await reader.cancel().catch(() => null);
          return { ok: false, status: 413, detail: tooLarge };
        }
        chunks.push(value);
      }
    } catch {
      return { ok: false, status: 400, detail: "the upload was interrupted; send it again" };
    }
  }
  const bytes = new Uint8Array(n);
  let at = 0;
  for (const c of chunks) {
    bytes.set(c, at);
    at += c.byteLength;
  }
  return { ok: true, bytes };
}
