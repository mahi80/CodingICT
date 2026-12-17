"use client";

// Market for this organisation: United States or India. It decides code set, claim format, time limits and which
// screens show. Changing it needs tenant-admin rights; the menu follows on the next page load.
import { useEffect, useState } from "react";

type Ready = { item: string; status: "built" | "partial" | "not_built"; note?: string };
type Profile = { name: string; currency: string; diagnosis_codes: string; procedure_codes: string; claim_formats: string[];
  privacy: string; time_limits: { step: string; limit: string }[]; readiness: Ready[] };
export type Market = { market: "US" | "IN" | "ALL"; set_by: string; at: number | null; profile: Profile | null; screens: string[] | null; note?: string };

const STATUS: Record<Ready["status"], [string, string]> = { built: ["Built", "#1f7a4d"], partial: ["Partly built", "#a86200"], not_built: ["Not built yet", "#6b7c78"] };
const CHOICES: [Market["market"], string][] = [["IN", "India"], ["US", "United States"], ["ALL", "Both (no market)"]];

export default function MarketSetting() {
  const [m, setM] = useState<Market | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { fetch("/api/market", { cache: "no-store" }).then((r) => r.json()).then(setM).catch(() => setErr("Could not load the market setting.")); }, []);

  async function choose(market: Market["market"]) {
    setBusy(true); setErr(null);
    try {
      const r = await fetch("/api/market", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ market }) });
      const j = await r.json();
      if (!r.ok) throw new Error(typeof j?.detail === "string" ? j.detail : `The server answered ${r.status}.`);
      setM(j);
      window.dispatchEvent(new Event("codingict:market"));
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  if (!m) return err ? <p className="err">{err}</p> : null;
  const p = m.profile;
  return (
    <section className="card grid" style={{ marginBottom: 24 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>Market</h2>
        <div className="row" role="group" aria-label="Market">
          {CHOICES.map(([k, label]) => (
            <button key={k} className={m.market === k ? "primary" : ""} aria-pressed={m.market === k} disabled={busy} onClick={() => choose(k)}>{label}</button>
          ))}
        </div>
      </div>
      {err && <div className="err" role="alert">{err}</div>}
      {!p && <p className="muted" style={{ margin: 0 }}>{m.note}</p>}
      {p && (
        <>
          <table className="t small">
            <tbody>
              <tr><td>Diagnosis codes</td><td>{p.diagnosis_codes}</td></tr>
              <tr><td>Procedure codes</td><td>{p.procedure_codes}</td></tr>
              <tr><td>Claim format</td><td>{p.claim_formats.join(", ")}</td></tr>
              <tr><td>Time limits</td><td>{p.time_limits.map((t) => `${t.step}: ${t.limit}`).join("; ")}</td></tr>
              <tr><td>Privacy</td><td>{p.privacy}</td></tr>
              <tr><td>Currency</td><td>{p.currency}</td></tr>
            </tbody>
          </table>
          <h3 style={{ margin: "4px 0 0" }}>Ready for {p.name}</h3>
          <ul className="small" style={{ margin: 0 }}>
            {p.readiness.map((r) => (
              <li key={r.item}><span style={{ color: STATUS[r.status][1], fontWeight: 600 }}>{STATUS[r.status][0]}:</span> {r.item}{r.note ? <span className="muted"> ({r.note})</span> : null}</li>
            ))}
          </ul>
        </>
      )}
      <p className="muted small" style={{ margin: 0 }}>Set by {m.set_by}{m.at ? ` on ${new Date(m.at * 1000).toLocaleString()}` : ""}. The menu shows only this market's screens.</p>
    </section>
  );
}
