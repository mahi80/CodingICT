"use client";

import { useCallback, useEffect, useState } from "react";
import MarketSetting from "@/components/MarketSetting";

type User = {
  email: string;
  name: string | null;
  provider: string | null;
  status: "pending" | "approved" | "denied";
  admin: boolean;
  role: string;
  created: number;
  last_login: number;
  decided_by: string | null;
};

const when = (t: number) => new Date(t * 1000).toLocaleString();
// What each role is for. Coder, team lead and physician are the three levels of the review ladder.
const ROLES: [string, string][] = [
  ["coder", "Coder · level 1"], ["supervisor", "Team lead · level 2"], ["physician", "Physician · level 3, answers only"],
  ["auditor", "Auditor · reads and audits"], ["tenant_admin", "Organisation admin"], ["platform_admin", "Platform admin"],
];

export default function Admin() {
  const [users, setUsers] = useState<User[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(async () => {
    const r = await fetch("/api/admin/users", { cache: "no-store" });
    if (!r.ok) return setErr(`Could not load users (${r.status})`);
    setUsers(await r.json());
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  async function decide(email: string, status: User["status"]) {
    const r = await fetch(`/api/admin/users/${encodeURIComponent(email)}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ status }),
    });
    if (!r.ok) setErr((await r.json()).detail ?? `Failed (${r.status})`);
    load();
  }
  async function setRole(email: string, role: string) {
    setErr(null);
    const r = await fetch(`/api/admin/users/${encodeURIComponent(email)}/role`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ role }),
    });
    if (!r.ok) setErr((await r.json().catch(() => ({}))).detail ?? `The role was not changed (${r.status})`);
    load();
  }
  const pending = users.filter((u) => u.status === "pending").length;
  return (
    <div>
      <MarketSetting />
      <h1>Access approvals</h1>
      <p className="muted">
        People who signed in with Google or Microsoft. Nobody can use the tool until approved. {pending} waiting.
      </p>
      {err && <p className="err">{err}</p>}
      <table className="t">
        <thead>
          <tr>
            <th>Email</th><th>Name</th><th>Provider</th><th>Status</th><th>Role</th><th>First sign-in</th><th>Last sign-in</th><th></th>
          </tr>
        </thead>
        <tbody>
          {users.map((u) => (
            <tr key={u.email}>
              <td>{u.email}{u.admin && <span className="pill">admin</span>}</td>
              <td>{u.name ?? "-"}</td>
              <td>{u.provider === "microsoft-entra-id" ? "Microsoft" : u.provider ?? "-"}</td>
              <td><span className={`badge ${u.status === "approved" ? "good" : u.status === "pending" ? "warn" : "crit"}`}>{u.status}</span></td>
              <td>
                <select value={u.role} onChange={(e) => setRole(u.email, e.target.value)} aria-label={`Role of ${u.email}`}>
                  {ROLES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
              </td>
              <td>{when(u.created)}</td>
              <td>{when(u.last_login)}</td>
              <td className="row-actions">
                {!u.admin && u.status !== "approved" && <button className="btn primary" onClick={() => decide(u.email, "approved")}>Approve</button>}
                {!u.admin && u.status !== "denied" && <button className="btn" onClick={() => decide(u.email, "denied")}>{u.status === "approved" ? "Revoke" : "Deny"}</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
