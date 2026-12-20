// Reading a request body that is about to be passed on to the API.
//
// A route that reads a body must be OUTSIDE the gate (the matcher in proxy.ts). For a request the gate runs on,
// Next.js takes the body into memory before any route code runs, waits for it to end, keeps only its first
// GATE_BODY_LIMIT bytes (experimental.proxyClientMaxBodySize in next.config.ts), drops the rest without an error
// and rewrites Content-Length to what it kept. A route behind the gate would be handed a file that has lost its
// end, with nothing in the request to show it: a scan is then refused as damaged, and a text file is read short
// without a word. Until 20 Dec 2026 the upload routes were behind the gate, with the limit raised to 16 MB so that
// nothing was cut; that had every caller's body held in memory before sign-in or key was looked at.
//
// Outside the gate the body arrives as a stream. A route first decides whether the caller may send at all (the
// session, or the sending system's key), and only then reads, with readBody, which stops at `max` bytes.
// scripts/smoke_uploads.py checks on the built app that a file reaches the API whole, that one over a limit is
// refused, and that a caller with no sign-in or key is answered before the body has arrived.
import "server-only";

export type Body = { ok: true; bytes: Uint8Array } | { ok: false; status: 400 | 413; detail: string };

/** How much more of a body that is already too large is read and thrown away, so that its sender can finish and
 *  then read the refusal. Past this the connection is closed on the sender. */
const DISCARD_MAX = 64 * 1024 * 1024;

/** The whole body when it is `max` bytes or fewer. Keeps nothing of a body as soon as it is larger. */
export async function readBody(req: Request, max: number, tooLarge: string): Promise<Body> {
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
          // The body is the live connection now, not a copy in memory. Cancelling it here closes the connection
          // under a sender that is still writing, and that sender sees a broken connection and never the reason.
          // So the rest is read and thrown away (none of it is kept), and then the sender is told.
          chunks.length = 0;
          let ended = false;
          for (let extra = 0; extra < DISCARD_MAX && !ended; ) {
            const next = await reader.read();
            ended = next.done;
            extra += next.value?.byteLength ?? 0;
          }
          if (!ended) await reader.cancel().catch(() => null);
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
