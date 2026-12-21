// The sizes the web service accepts, in one place. This file imports nothing, because next.config.ts reads it too.

/** What Next.js keeps of a request body for a path behind the gate (experimental.proxyClientMaxBodySize, read by
 *  next.config.ts). Behind the gate are the pages and sign-in: nothing there takes an upload, and the forms posted
 *  there (sign in, sign out) are a few hundred bytes. A larger body is cut to this size, with no sign of it, so no
 *  route that reads a body may be behind the gate: lib/body.ts and proxy.ts say why. */
export const GATE_BODY_LIMIT = 64 * 1024;

/** A signed-in person's upload. The API then applies its own limit of 12 MB and words the refusal. */
export const MAX_UPLOAD = 13 * 1024 * 1024;

/** A patient bundle: one zip of a patient's documents (ml/codingict/ingest/bundle.py MAX_BUNDLE_BYTES is 60 MB). */
export const MAX_BUNDLE = 61 * 1024 * 1024;

/** One HL7 v2, FHIR or C-CDA document from a sending system. */
export const MAX_DOCUMENT = 2_000_000;

/** One scan or file from a sending system: the API's own limit (ml/codingict/intake.py MAX_BYTES). */
export const MAX_FILE = 12 * 1024 * 1024;

/** The header an upload names its file in. A name often holds a patient's name or number, and an address ends up
 *  in request logs, so the name is never put in the address. Percent-encoded: a header carries ASCII only. */
export const FILE_NAME_HEADER = "X-File-Name";
export const fileNameHeader = (name: string): Record<string, string> => ({ [FILE_NAME_HEADER]: encodeURIComponent(name) });
