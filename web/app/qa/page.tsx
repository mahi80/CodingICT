"use client";

// QA audit: a blind re-code of a weekly sample of finished claims. The auditor sees the note, never the system's codes,
// until they have entered their own. Results feed the router's per-family calibration.
import { useCallback, useEffect, useState } from "react";
import Assurance from "@/components/Assurance";
import OpsAlerts from "@/components/OpsAlerts";

type Item = { encounter_id: string; week: string; lane: string; status: string; auditor: string | null;
  result?: { proposed_codes: string[]; final_codes: string[]; agreed: boolean; missed: string[]; extra: string[] } };
type Lane = { audited: number; agreed: number; agreement_pct: number | null; lower_bound_pct: number | null };
type Report = { audited: number; open: number; lanes: Record<string, Lane>; families: { family: string; audited: number; agreement_pct: number }[]; note: string };

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api${path}`, { method: body === undefined ? "GET" : "POST", cache: "no-store",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  const j = await res.json().catch(() => null);
  if (!res.ok) throw new Error(typeof j?.detail === "string" ? j.detail : `The server answered ${res.status}.`);
  return j as T;
}

export default function QaPage() {
  const [items, setItems] = useState<Item[]>([]);
  const [rep, setRep] = useState<Report | null>(null);
  const [sel, setSel] = useState<Item | null>(null);
  const [note, setNote] = useState("");
  const [codes, setCodes] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [pct, setPct] = useState("5");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setItems(await call<Item[]>("/qa/items").catch(() => []));
    setRep(await call<Report>("/qa/report").catch(() => null));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function open(i: Item) {
    setSel(i); setCodes(""); setErr(null);
    setNote(i.status === "open" ? (await call<{ text: string }>(`/qa/items/${i.encounter_id}/note`).catch(() => ({ text: "" }))).text : "");
  }

  return (
    <div className="grid" style={{ maxWidth: 1080 }}>
      <div>
        <h1>QA audit</h1>
        <p className="muted">Each week a share of finished claims is re-coded blind: you see the note, not the system's codes, until you enter yours. Agreement is scored for auto-coded and coder-finished claims separately, and the results tune when the system may code on its own. The coder who finished a claim cannot audit it.</p>
      </div>
      <OpsAlerts />
      <Assurance />
      {err && <div className="err" role="alert">{err}</div>}
      <section className="card row" style={{ gap: 16 }}>
        <label className="field" style={{ maxWidth: 140 }}><span>Share to sample (%)</span><input inputMode="decimal" value={pct} onChange={(e) => setPct(e.target.value)} /></label>
        <button className="primary" disabled={busy} onClick={async () => {
          setBusy(true); setErr(null);
          try { const d = await call<{ drawn: number; auto: number; coder: number; week: string }>("/qa/sample", { pct: Number(pct) || 5 }); setMsg(`${d.week}: drew ${d.drawn} (${d.auto} auto-coded, ${d.coder} coder-finished)`); await load(); }
          catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
        }}>Draw this week's sample</button>
        {msg && <span className="small" role="status">{msg}</span>}
      </section>
      {rep && rep.audited > 0 && (
        <section className="card">
          <div className="row" style={{ gap: 28 }}>
            {Object.entries(rep.lanes).map(([k, l]) => (
              <div key={k}><div className="muted small">{k === "auto" ? "Auto-coded claims" : "Coder-finished claims"}: agreement</div>
                <strong style={{ fontSize: 20 }}>{l.agreement_pct == null ? "-" : `${l.agreement_pct}%`}</strong> <span className="muted small">{l.agreed} of {l.audited}{l.lower_bound_pct != null ? `, at least ${l.lower_bound_pct}%` : ""}</span></div>))}
            <div><div className="muted small">Still to audit</div><strong style={{ fontSize: 20 }}>{rep.open}</strong></div>
          </div>
          {!!rep.families.length && <p className="small" style={{ margin: "8px 0 0" }}>Weakest code families: {rep.families.slice(0, 6).map((f) => `${f.family} ${f.agreement_pct}% (${f.audited})`).join(" · ")}</p>}
          <p className="muted small" style={{ margin: "6px 0 0" }}>{rep.note}</p>
        </section>
      )}
      <div className="grid g2" style={{ alignItems: "start" }}>
        <section className="card">
          <table className="t">
            <thead><tr><th>Encounter</th><th>Week</th><th>Lane</th><th>Status</th></tr></thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.encounter_id + i.week} className={`click ${sel?.encounter_id === i.encounter_id ? "sel" : ""}`} onClick={() => open(i)}>
                  <td className="mono small">{i.encounter_id}</td><td className="small">{i.week}</td><td>{i.lane === "auto" ? "auto-coded" : "coder"}</td>
                  <td style={{ color: i.status === "open" ? "#a86200" : i.result?.agreed ? "#1f7a4d" : "#b42318" }}>{i.status === "open" ? "to audit" : i.result?.agreed ? "agreed" : "differs"}</td>
                </tr>))}
              {!items.length && <tr><td colSpan={4} className="muted">No sample yet. Draw this week's sample to start.</td></tr>}
            </tbody>
          </table>
        </section>
        {sel && (
          <section className="card grid">
            <h2 style={{ margin: 0 }}>{sel.encounter_id}</h2>
            {sel.status === "open" ? (
              <>
                <pre className="small" style={{ whiteSpace: "pre-wrap", background: "#f6f7f4", padding: 10, borderRadius: 6, maxHeight: 320, overflow: "auto", margin: 0 }}>{note || "No note text stored for this encounter."}</pre>
                <label className="field"><span>Codes you would bill (ICD-10-CM, comma separated)</span><input value={codes} onChange={(e) => setCodes(e.target.value)} /></label>
                <div className="row"><button className="primary" disabled={busy || !codes.trim()} onClick={async () => {
                  setBusy(true); setErr(null);
                  try { await call(`/qa/items/${sel.encounter_id}/audit`, { codes: codes.split(/[,\s]+/).filter(Boolean) }); await load(); const fresh = (await call<Item[]>("/qa/items")).find((x) => x.encounter_id === sel.encounter_id); if (fresh) setSel(fresh); }
                  catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
                }}>Record audit and compare</button></div>
              </>
            ) : sel.result && (
              <div className="small">
                <div><strong>{sel.result.agreed ? "Agreed." : "Differs."}</strong> Audited by {sel.auditor}.</div>
                <div>System: {sel.result.proposed_codes.join(", ")}</div>
                <div>Auditor: {sel.result.final_codes.join(", ")}</div>
                {!!sel.result.missed.length && <div style={{ color: "#b42318" }}>Missed by the system: {sel.result.missed.join(", ")}</div>}
                {!!sel.result.extra.length && <div style={{ color: "#b42318" }}>Not supported per the auditor: {sel.result.extra.join(", ")}</div>}
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
