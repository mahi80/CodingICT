// Server-only helpers for calling the FastAPI backend with the shared secret.
import "server-only";

// CODINGICT_API_HOSTPORT is what Render's `fromService: hostport` provides for a private service.
export const BACKEND =
  process.env.CODINGICT_API_URL ??
  (process.env.CODINGICT_API_HOSTPORT ? `http://${process.env.CODINGICT_API_HOSTPORT}` : "http://127.0.0.1:8000");

export function backendHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const h: Record<string, string> = { ...extra };
  if (process.env.BACKEND_TOKEN) h["x-backend-token"] = process.env.BACKEND_TOKEN;
  return h;
}

export type Access = { status: "pending" | "approved" | "denied"; admin: boolean };

/** Record a sign-in (or re-check one) and return what the backend says this person may do. */
export async function recordLogin(email: string, name?: string | null, provider?: string, emailVerified = false,
                                  msTenant: string | null = null): Promise<Access> {
  const r = await fetch(`${BACKEND}/auth/users/login`, {
    method: "POST",
    headers: backendHeaders({ "content-type": "application/json" }),
    body: JSON.stringify({ email, name: name ?? null, provider: provider ?? null, email_verified: emailVerified,
                          ms_tenant: msTenant }),
    cache: "no-store",
  });
  if (!r.ok) throw new Error(`backend ${r.status}`);
  const u = await r.json();
  return { status: u.status, admin: !!u.admin };
}

export async function accessOf(email: string): Promise<Access | null> {
  const r = await fetch(`${BACKEND}/auth/users/${encodeURIComponent(email)}`, {
    headers: backendHeaders(),
    cache: "no-store",
  });
  if (!r.ok) return null;
  const u = await r.json();
  return { status: u.status, admin: !!u.admin };
}
