"use client";

// Model releases (Milestone 9): which model is live, candidates waiting for approval, a shadow comparison on
// coder-verified encounters, approval by a second admin, and rollback. Every change is recorded with fingerprints.
import { useCallback, useEffect, useState } from "react";
import { api, type ReleaseStatus, type ShadowReport } from "@/lib/api";

export default function Releases({ models }: { models: string[] }) {
  const [st, setSt] = useState<ReleaseStatus | null>(null);
  const [shadow, setShadow] = useState<Record<string, ShadowReport>>({});
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [reason, setReason] = useState("");
  const load = useCallback(() => api.releases().then(setSt).catch((e) => setErr(String(e.message || e))), []);
  useEffect(() => { load(); }, [load]);
  async function act(key: string, fn: () => Promise<unknown>) {
    setBusy(key); setErr("");
    try { await fn(); await load(); } catch (e) { setErr(String((e as Error).message || e)); }
    setBusy("");
  }
  if (!st) return null;
  const pending = new Set(st.pending.map((p) => p.model));
  const others = models.filter((m) => m !== st.live && !pending.has(m));
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <h2>Releases <span className="muted small">{st.mode === "approval" ? "a second admin approves every promotion" : "automatic promotion"}</span></h2>
      <p className="small">Live model: <strong>{st.live}</strong> <span className="muted">fingerprint {st.live_fingerprint?.slice(0, 12) ?? "none"}</span></p>
      {err && <div className="err" role="status">{err}</div>}
      {st.pending.length > 0 && (
        <table className="t">
          <thead><tr><th>Waiting for approval</th><th>Nominated by</th><th>Shadow comparison</th><th></th></tr></thead>
          <tbody>
            {st.pending.map((p) => {
              const s = shadow[p.model];
              return (
                <tr key={p.model}>
                  <td>{p.model}<div className="muted small">{p.reason}</div></td>
                  <td>{p.by}</td>
                  <td className="small">{s ? <>
                    {s.cases} verified cases: candidate right {s.candidate_correct}, live right {s.live_correct};
                    only the candidate right on {s.candidate_only_correct}, only live on {s.live_only_correct}. <strong>{s.verdict}</strong>
                  </> : <span className="muted">not run in this session</span>}</td>
                  <td className="row">
                    <button disabled={!!busy} onClick={() => act(`s-${p.model}`, async () => setShadow({ ...shadow, [p.model]: await api.releaseShadow(p.model) }))}>
                      {busy === `s-${p.model}` ? "Comparing…" : "Run shadow"}</button>
                    <button className="primary" disabled={!!busy} onClick={() => act(`a-${p.model}`, () => api.releaseApprove(p.model))}
                      title="Goes live only if the shadow comparison is eligible and you did not nominate it">Approve</button>
                    <button className="ghost" disabled={!!busy} onClick={() => act(`r-${p.model}`, () => api.releaseReject(p.model))}>Reject</button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {others.length > 0 && (
        <p className="small">Nominate a trained model: {others.map((m) => (
          <button key={m} className="ghost small" disabled={!!busy} onClick={() => act(`n-${m}`, () => api.releaseNominate(m))}>{m}</button>
        ))}</p>
      )}
      <div className="row">
        <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why roll back (required)" style={{ minWidth: 280 }} />
        <button disabled={!!busy || reason.trim().length < 3} onClick={() => act("rb", () => api.releaseRollback(reason).then(() => setReason("")))}>
          Roll back to the previous release</button>
      </div>
      {st.history.length > 0 && (
        <details>
          <summary className="small">Release history ({st.history.length})</summary>
          <table className="t small">
            <thead><tr><th>#</th><th>When</th><th>What</th><th>Model</th><th>By</th><th>Approved by</th><th>Reason</th></tr></thead>
            <tbody>
              {[...st.history].reverse().map((h) => (
                <tr key={h.seq}><td>{h.seq}</td><td>{new Date(h.at * 1000).toLocaleString()}</td><td>{h.action.replace("_", " ")}</td>
                  <td>{h.model}</td><td>{h.by}</td><td>{h.approved_by ?? ""}</td><td>{h.reason}</td></tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </div>
  );
}
