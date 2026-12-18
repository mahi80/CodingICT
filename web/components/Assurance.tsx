"use client";

// Intelligence Assurance: a second line outside the coding path. It re-checks every auto-coded claim, keeps a
// tamper-evident log, and pauses auto-coding for a code family that fails. Only a person turns it back on.
import { useCallback, useEffect, useState } from "react";
import { api, type AssuranceReport } from "@/lib/api";

const RULE: Record<string, string> = {
  negated: "coded from negated text", historical: "coded from history", family: "coded from family history",
  uncertain: "coded from uncertain wording", unsupported: "no supporting text", invalid_on_date: "not valid on the date",
  llm_objection_unresolved: "AI objection left unresolved", documentation_gap: "documentation gap", em_mismatch: "E/M level differs",
  check_failed: "check could not run",
};

export default function Assurance() {
  const [r, setR] = useState<AssuranceReport | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [why, setWhy] = useState<Record<string, string>>({});
  const load = useCallback(() => api.assurance().then(setR).catch((e) => setErr(String(e.message || e))), []);
  useEffect(() => { load(); }, [load]);
  async function act(key: string, fn: () => Promise<unknown>) {
    setBusy(key); setErr("");
    try { await fn(); await load(); } catch (e) { setErr(String((e as Error).message || e)); }
    setBusy("");
  }
  const paused = Object.entries(r?.controls.families ?? {});
  return (
    <section className="card grid">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>Intelligence Assurance <span className="muted small">{r?.week}</span></h2>
        <button disabled={!!busy} onClick={() => act("run", api.assuranceRun)}>{busy === "run" ? "Checking…" : "Check auto-coded claims now"}</button>
      </div>
      <p className="muted small" style={{ margin: 0 }}>Every auto-coded claim is checked again outside the coding path. A code family with a serious finding stops auto-coding until a person turns it back on.</p>
      {err && <div className="err" role="alert">{err}</div>}
      {r && (
        <>
          <p className="small" style={{ margin: 0 }}>
            {r.reverified} auto-coded claim(s) checked this week; {r.with_hard_findings} with a serious finding.
            {r.llm_disagreement_rate != null && ` AI second opinion disagreed on ${Math.round(r.llm_disagreement_rate * 100)}%.`}
            {" "}Log: {r.chain.entries} entries, chain intact.
          </p>
          {r.store.mode === "file" && (
            <p className="muted small" style={{ margin: 0 }}>The log is a file on the application&apos;s disk. Any edit to it would show, but the application could write to it. A separate database login closes that (see the runbook).</p>
          )}
          {r.store.mode === "postgres" && r.store.separated && (
            <p className="small" style={{ margin: 0 }}>The log is in PostgreSQL. The server confirms the application&apos;s login ({r.store.reader}) can read it and cannot change it; only {r.store.writer} can add to it.</p>
          )}
          {r.store.mode === "postgres" && !r.store.separated && (
            <div className="err" role="alert">The assurance log is in PostgreSQL but is not properly separated from the application: {r.store.problems.join("; ")}</div>
          )}
          {Object.keys(r.findings_by_rule).length > 0 && (
            <p className="small" style={{ margin: 0 }}>Findings: {Object.entries(r.findings_by_rule).map(([k, n]) => `${RULE[k] ?? k} ${n}`).join("; ")}</p>
          )}
          {r.controls.all && <div className="err" role="status">Auto-coding paused for this whole workspace: {r.controls.all.reason}</div>}
          {paused.length > 0 && (
            <table className="t small">
              <thead><tr><th>Paused family</th><th>Why</th><th>Turn auto-coding back on</th></tr></thead>
              <tbody>
                {paused.map(([fam, c]) => (
                  <tr key={fam}>
                    <td><strong>{fam}</strong></td><td>{c.reason}</td>
                    <td className="row">
                      <input placeholder="Reason (required)" value={why[fam] ?? ""} onChange={(e) => setWhy({ ...why, [fam]: e.target.value })} />
                      <button disabled={!!busy || (why[fam] ?? "").trim().length < 3}
                        onClick={() => act(`r-${fam}`, () => api.assuranceRestore(fam, why[fam]))}>Restore</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {r.controls.all && (
            <div className="row">
              <input placeholder="Reason to restore the whole workspace (required)" value={why.all ?? ""} onChange={(e) => setWhy({ ...why, all: e.target.value })} style={{ minWidth: 320 }} />
              <button disabled={!!busy || (why.all ?? "").trim().length < 3} onClick={() => act("r-all", () => api.assuranceRestore(null, why.all))}>Restore all</button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
