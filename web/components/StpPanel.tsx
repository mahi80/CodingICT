"use client";

// Straight-through-processing report for one model: coverage, selective risk and false-accept rate, overall and per risk tier.
// A tier only "meets target" when the upper end of its 95% interval is under the target, so a clean run on a few claims is
// shown as unproven. Computed on the model's own held-out test file.
import { useCallback, useEffect, useState } from "react";

type Row = {
  n: number; auto: number; coverage: number | null; selective_risk: number | null; selective_risk_ci95: [number, number] | null;
  errors_auto_processed: number; false_accept_rate: number | null; wrong_total: number; verdict: string;
};
type Thr = { threshold: number; coverage: number; selective_risk: number; auto: number } | null;
type Stp = {
  target_selective_risk: number; min_auto_for_proof: number; overall: Row; tiers: Record<string, Row>;
  tier_rule: Record<string, string>; threshold_for_target: Record<string, Thr>; synthetic: boolean;
};

const p1 = (x: number | null | undefined) => (x == null ? "–" : `${(x * 100).toFixed(1)}%`);
const tone = (v: string) => (v === "meets target" ? "good" : v.startsWith("unproven") ? "warn" : v === "above target" ? "bad" : "info");

export default function StpPanel({ model }: { model: string }) {
  const [stp, setStp] = useState<Stp | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const poll = useCallback(async (): Promise<boolean> => {
    const j = await fetch(`/api/stp/${encodeURIComponent(model)}`, { cache: "no-store" }).then((r) => r.json());
    setStp(j.stp ?? null);
    if (j.job?.status === "error") setErr(j.job.error ?? "The report could not be computed.");
    return j.job?.status === "running";
  }, [model]);

  useEffect(() => {
    let alive = true;
    setStp(undefined); setErr(null); setBusy(false);
    (async () => {
      try { if (await poll() && alive) { setBusy(true); await waitDone(); } } catch { if (alive) setStp(null); }
    })();
    async function waitDone() {
      while (alive && (await poll())) await new Promise((r) => setTimeout(r, 4000));
      if (alive) setBusy(false);
    }
    return () => { alive = false; };
  }, [poll]);

  async function compute() {
    setBusy(true); setErr(null);
    try {
      const r = await fetch(`/api/stp/${encodeURIComponent(model)}`, { method: "POST", cache: "no-store" });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? "Could not start the report.");
      while (await poll()) await new Promise((x) => setTimeout(x, 4000));
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  if (stp === undefined) return null;
  const rows: [string, Row][] = stp ? [["All claims", stp.overall], ...Object.entries(stp.tiers).map(([k, v]) => [`${k} risk`, v] as [string, Row])] : [];
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>Straight-through processing by risk tier</h3>
        <button disabled={busy} onClick={compute}>{busy ? "Computing… (a few minutes)" : stp ? "Recompute" : "Compute report"}</button>
      </div>
      {err && <div className="err" role="alert" style={{ marginTop: 8 }}>{err}</div>}
      {!stp && <p className="muted">Not computed for this model yet. It uses the model&apos;s held-out test set and takes a few seconds.</p>}
      {stp && (
        <>
          <p className="muted small">
            Target: at most {p1(stp.target_selective_risk)} wrong among auto-processed claims. A tier meets the target only when the top of its 95% interval is under it
            and at least {stp.min_auto_for_proof} claims were auto-processed.{stp.synthetic ? " These claims are synthetic, so this shows how the report works, not real-world safety." : ""}
          </p>
          <table className="t">
            <thead><tr><th>Group</th><th className="num">Claims</th><th className="num">Auto-processed</th><th className="num">Coverage</th>
              <th className="num">Selective risk (95% interval)</th><th className="num">False-accept rate</th><th>Result</th></tr></thead>
            <tbody>
              {rows.map(([k, r]) => (
                <tr key={k}>
                  <td>{k}</td><td className="num">{r.n}</td><td className="num">{r.auto}</td><td className="num">{p1(r.coverage)}</td>
                  <td className="num">{p1(r.selective_risk)}{r.selective_risk_ci95 ? ` (${p1(r.selective_risk_ci95[0])}–${p1(r.selective_risk_ci95[1])})` : ""}</td>
                  <td className="num">{r.false_accept_rate == null ? "–" : `${p1(r.false_accept_rate)} (${r.errors_auto_processed}/${r.wrong_total})`}</td>
                  <td><span className={`badge ${tone(r.verdict)}`}>{r.verdict}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="small muted" style={{ marginTop: 8 }}>
            Tiers: high = {stp.tier_rule.high}; medium = {stp.tier_rule.medium}; low = {stp.tier_rule.low}.
          </div>
          <div className="small" style={{ marginTop: 6 }}>
            Lowest score cut-off that meets the target:{" "}
            {Object.entries(stp.threshold_for_target).map(([k, t]) => `${k}: ${t ? `${t.threshold.toFixed(2)} (coverage ${p1(t.coverage)})` : "none found"}`).join(" · ")}
          </div>
        </>
      )}
    </div>
  );
}
