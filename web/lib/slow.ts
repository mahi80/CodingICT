// A request to the API that may take long: reading an uploaded scan, or a batch. Node's built-in fetch gives up when the
// API has not answered within five minutes (undici's default headers timeout), although the API goes on and files the
// upload; the person or the sending system then sees a failure and sends it again (TODO 101). These requests wait up
// to UPLOAD_WAIT_MINUTES (default 30) instead. Everything else keeps the defaults.
import "server-only";
import { Agent, fetch as undiciFetch } from "undici";

const minutes = Math.max(5, Math.min(120, Number(process.env.UPLOAD_WAIT_MINUTES) || 30));
const patient = new Agent({ headersTimeout: minutes * 60_000, bodyTimeout: minutes * 60_000, connectTimeout: 30_000 });

// The API addresses that read files or batches, and so may take longer than five minutes.
export const SLOW_PATHS = ["ingest/document", "ingest/bundle", "intake/document", "intake/csv", "intake/sas", "intake/bill", "inbound/files",
  "inbound/documents"];

export function isSlow(method: string, target: string): boolean {
  return method === "POST" && SLOW_PATHS.some((p) => target === p || target.startsWith(`${p}?`));
}

/** fetch with the long wait; same arguments and answer as the global fetch. */
export async function slowFetch(url: string, init: RequestInit): Promise<Response> {
  const { cache: _cache, ...rest } = init;          // undici's fetch keeps no cache: the option is left out, not refused
  void _cache;
  const r = await undiciFetch(url, { ...(rest as object), dispatcher: patient } as Parameters<typeof undiciFetch>[1]);
  return r as unknown as Response;
}

export const UPLOAD_WAIT = minutes;
