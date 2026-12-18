// The sizes the web service accepts, in one place. This file imports nothing, because next.config.ts reads it too.

/** What Next.js keeps of a request body (experimental.proxyClientMaxBodySize). A larger body reaches a route with
 *  its end missing and no sign of it, so this stays well above every limit below: lib/body.ts says why and by how
 *  much. */
export const PROXY_BODY_LIMIT = 16 * 1024 * 1024;

/** A signed-in person's upload. The API then applies its own limit of 12 MB and words the refusal. */
export const MAX_UPLOAD = 13 * 1024 * 1024;

/** One HL7 v2, FHIR or C-CDA document from a sending system. */
export const MAX_DOCUMENT = 2_000_000;

/** One scan or file from a sending system: the API's own limit (ml/codingict/intake.py MAX_BYTES). */
export const MAX_FILE = 12 * 1024 * 1024;
