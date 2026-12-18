"use client";

// Operational alerts: things that need a person (a paused code family, an altered log, undeliverable billing
// messages, a failing background worker). They carry ids and counts, never patient details.
import { useCallback, useEffect, useState } from "react";
import { api, type OpsAlerts as Alerts } from "@/lib/api";

export default function OpsAlerts() {
  const [r, setR] = useState<Alerts | null>(null);
  const [err, setErr] = useState("");
  const [note, setNote] = useState<Record<string, string>>({});
  const load = useCallback(() => api.opsAlerts().then(setR).catch((e) => setErr(String(e.message || e))), []);
  useEffect(() => { load(); }, [load]);
  if (!r && !err) return null;
  const open = (r?.alerts ?? []).filter((a) => a.open);
  return (
    <section className="card grid">
      <h2 style={{ margin: 0 }}>Alerts <span className="muted small">{r ? `${r.open} open` : ""}</span></h2>
      {err && <div className="err" role="alert">{err}</div>}
      {r && !r.channels.webhook && !r.channels.email && (
        <p className="small muted" style={{ margin: 0 }}>No alert channel is set up, so alerts are only listed here. Set ALERT_WEBHOOK_URL, or SMTP_HOST, ALERT_FROM and ALERT_TO, on the API.</p>
      )}
      {open.length === 0 ? <p className="small" style={{ margin: 0 }}>Nothing needs attention.</p> : (
        <table className="t small">
          <thead><tr><th>Severity</th><th>What</th><th>Times</th><th>Resolve</th></tr></thead>
          <tbody>
            {open.map((a) => (
              <tr key={a.key}>
                <td><span className={`badge ${a.severity === "critical" ? "bad" : "warn"}`}>{a.severity}</span></td>
                <td><strong>{a.title}</strong><div className="muted">{a.detail}</div></td>
                <td>{a.count}</td>
                <td className="row">
                  <input placeholder="What was done (required)" value={note[a.key] ?? ""} onChange={(e) => setNote({ ...note, [a.key]: e.target.value })} />
                  <button disabled={(note[a.key] ?? "").trim().length < 3}
                    onClick={() => api.opsAlertResolve(a.key, note[a.key]).then(load).catch((e) => setErr(String(e.message || e)))}>Resolve</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
