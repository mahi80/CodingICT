"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { HBars, LineChart } from "@/components/Charts";
import StpPanel from "@/components/StpPanel";
import { api, pct, type ModelInfo, type Report } from "@/lib/api";

const PIPELINES: Record<string, string> = {
  tfidf_end_to_end: "TF-IDF end-to-end",
  tfidf_plus_rules: "TF-IDF + guideline rules",
  transformer_plus_rules: "Transformer + guideline rules",
  automl_ensemble_plus_rules: "AutoML ensemble + guideline rules",
};

const CONCEPT_MODELS: Record<string, string> = {
  transformer: "Transformer (label attention)",
  tfidf_logreg: "TF-IDF + LogReg",
  automl_ensemble: "AutoML ensemble",
};

type Desk = {
  claims: number; cashless: number; reimbursement: number;
  preauth_decision_minutes: { n: number; median: number | null; p90: number | null };
  bill_to_settlement_hours: { n: number; median: number | null; p90: number | null };
  within_irdai_limit_pct: number | null; query_rate_pct: number | null; denial_rate_pct: number | null;
  enhancement_rate_pct: number | null; payment_failure_pct: number | null; payments: number;
};
const num = (v: number | null, unit = "") => (v === null || v === undefined ? "–" : `${v}${unit}`);

// India: there is no coding model trained on WHO ICD-10 charts yet, so the coding report below is the US model's,
// shown only as how measurement works. What India does measure today is the claims desk, from its own events.
function IndiaMeasures() {
  const [d, setD] = useState<Desk | null>(null);
  useEffect(() => { fetch("/api/tpa/metrics", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then(setD).catch(() => null); }, []);
  return (
    <div className="grid" style={{ gap: 16, marginBottom: 24 }}>
      <div className="card" style={{ borderColor: "var(--warning)" }}>
        <h2 style={{ marginTop: 0 }}>India: what is measured</h2>
        <p className="small" style={{ margin: 0 }}>
          <b>Coding (WHO ICD-10): not measured yet.</b> No hospital&apos;s coded charts have been loaded, so there is no India
          coding model to score. In a pilot, the hospital&apos;s coders review claims for a few weeks in shadow mode; that gives
          the labelled charts, and this page then shows the same report for the India model: share auto-coded, accuracy of
          what was auto-coded, by specialty. Until then, the report further down is the <b>US model (ICD-10-CM, synthetic
          notes)</b>, shown only to explain how every model is measured.
        </p>
      </div>
      <div className="card">
        <h2 style={{ marginTop: 0 }}>Claims desk (this market, from its own claim events)</h2>
        {!d ? <div className="muted small">Loading…</div> : d.claims === 0 ? <div className="muted small">No cashless or reimbursement claims yet.</div> : (
          <>
            <div className="grid g4">
              <div className="card stat"><div className="v">{num(d.within_irdai_limit_pct, "%")}</div><div className="l">Decided within the IRDAI time limits</div></div>
              <div className="card stat"><div className="v">{num(d.preauth_decision_minutes.median, " min")}</div><div className="l">Pre-auth decision, median (n={d.preauth_decision_minutes.n})</div></div>
              <div className="card stat"><div className="v">{num(d.bill_to_settlement_hours.median, " h")}</div><div className="l">Final bill to settlement, median (n={d.bill_to_settlement_hours.n})</div></div>
              <div className="card stat"><div className="v">{num(d.query_rate_pct, "%")}</div><div className="l">Claims with a query</div></div>
            </div>
            <div className="muted small" style={{ marginTop: 8 }}>
              {d.claims} claims ({d.cashless} cashless, {d.reimbursement} reimbursement) · denied {num(d.denial_rate_pct, "%")} ·
              enhancement asked {num(d.enhancement_rate_pct, "%")} · payment failures {num(d.payment_failure_pct, "%")} of {d.payments}.
              Synthetic demo claims count like any other: these are operating measures of this desk, not benchmarks.
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function Metrics() {
  const params = useSearchParams();
  const [market, setMarket] = useState<string | null>(null);
  useEffect(() => { fetch("/api/market", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then((m) => setMarket(m?.market ?? null)).catch(() => null); }, []);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [model, setModel] = useState<string | null>(params.get("model"));
  const [rep, setRep] = useState<Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [table, setTable] = useState(false);

  useEffect(() => { api.models().then((m) => { setModels(m); if (!model && m[0]) setModel(m[0].name); }); }, [model]);
  useEffect(() => { if (model) api.report(model).then(setRep).catch((e) => setErr(e.message)); }, [model]);

  if (err) return <div className="err">{err}</div>;
  if (!rep) return <div className="card">Loading report…</div>;
  const r = rep.routing;
  const budget = r.budget_curve.map((p) => ({ x: p.automation_rate, y: p.auto_accuracy }));
  const yMin = Math.floor(Math.min(...budget.map((p) => p.y)) * 10) / 10;

  return (
    <>
      {market === "IN" && <IndiaMeasures />}
      <div className="header">
        <div>
          <h1>{market === "IN" ? "How a coding model is measured (US model, for illustration)" : "Model metrics"}</h1>
          <div className="muted">
            Held-out test set: {rep.dataset.test} encounters{rep.dataset.synthetic ? " (synthetic)" : ` from ${rep.dataset.source}`}. Nothing here was tuned on these encounters.
          </div>
        </div>
        <select value={model ?? ""} onChange={(e) => setModel(e.target.value)} style={{ width: 240 }}>
          {models.map((m) => <option key={m.name} value={m.name}>{m.name}</option>)}
        </select>
      </div>
      {rep.dataset.synthetic && (
        <div className="card small" style={{ marginBottom: 16, borderColor: "var(--warning)" }}>
          These numbers come from synthetic notes whose gold codes were produced by the same guideline engine. They show that the pipeline works end to end. They are <b>not</b> a claim about accuracy on real charts. Upload coder-labeled data on the Data &amp; training page to measure that.
        </div>
      )}

      <div className="grid g4" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="v">{pct(r.automation_rate)}</div><div className="l">Claims auto-coded (no human)</div></div>
        <div className="card stat"><div className="v">{pct(r.auto_accuracy)}</div><div className="l">Accuracy of auto-coded claims (target {pct(r.target_precision, 0)})</div></div>
        <div className="card stat"><div className="v">{pct(r.errors_caught_by_review)}</div><div className="l">Wrong claims caught by routing to review</div></div>
        <div className="card stat"><div className="v">{pct(rep.pipeline_claim_accuracy)}</div><div className="l">Claim accuracy, all encounters (codes + E/M exact)</div></div>
      </div>

      {model && <StpPanel model={model} />}

      <div className="grid g2">
        <div className="card">
          <h2>Automation vs accuracy</h2>
          <p className="small muted">Claims are ranked by router score, and the most confident X% are auto-coded. The point marks the threshold calibrated on dev data.</p>
          <LineChart points={budget} xLabel="Share auto-coded" yLabel="Accuracy of auto-coded" yMin={yMin} yMax={1}
                     mark={r.auto_accuracy != null ? { x: r.automation_rate, y: r.auto_accuracy, label: "operating point" } : undefined}
                     ariaLabel="Accuracy of auto-coded claims as the automation rate increases" />
        </div>
        <div className="card">
          <h2>Claim-code micro-F1 by approach</h2>
          <p className="small muted">The same test notes run through each approach. Rules turn concepts into combination codes and remove integral symptoms.</p>
          <HBars rows={Object.entries(rep.claim_codes).map(([k, v]) => ({ label: PIPELINES[k] ?? k, value: v.micro_f1, note: `exact-match ${pct(v.exact_match)}` }))} />
          <h3 style={{ marginTop: 16 }}>Concept extraction (micro-F1)</h3>
          <HBars rows={Object.entries(rep.concept_extraction).map(([k, v]) => ({ label: CONCEPT_MODELS[k] ?? k, value: v.micro_f1 }))} />
          <p className="small muted">E/M level accuracy (MDM rules): <b>{pct(rep.em_accuracy)}</b></p>
        </div>
      </div>

      <div className="grid g2" style={{ marginTop: 16 }}>
        <div className="card">
          <h2>By specialty</h2>
          <table className="t">
            <thead><tr><th>Specialty</th><th className="num">n</th><th className="num">Auto-coded</th><th className="num">Auto accuracy</th><th className="num">Pipeline accuracy</th></tr></thead>
            <tbody>{rep.by_specialty.map((s) => (
              <tr key={s.specialty}><td>{s.specialty}</td><td className="num">{s.n}</td><td className="num">{pct(s.automation_rate)}</td><td className="num">{pct(s.auto_accuracy)}</td><td className="num">{pct(s.pipeline_accuracy)}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <div className="card">
          <h2>What the router looks at</h2>
          <p className="small muted">LightGBM feature importance (share of total gain).</p>
          <HBars rows={Object.entries(r.feature_importance).slice(0, 8).map(([k, v]) => ({ label: k, value: v }))}
                 max={Math.max(...Object.values(r.feature_importance))} />
        </div>
      </div>

      {r.calibration && (
        <div className="card" style={{ marginTop: 16 }}>
          <h2>Router calibration and selective risk</h2>
          <p className="muted small">
            Coverage = auto-processed / all test encounters ({pct(r.coverage ?? r.automation_rate)}). Selective risk = wrong claims
            among auto-processed ({pct(r.selective_risk ?? null, 2)}). Expected calibration error {pct(r.calibration.ece, 2)},
            Brier score {r.calibration.brier.toFixed(4)}: how far the router&apos;s P(correct) is from what actually happened.
          </p>
          <table className="t">
            <thead><tr><th>Router score</th><th className="num">Claims</th><th className="num">Mean score</th><th className="num">Actually correct</th></tr></thead>
            <tbody>{r.calibration.reliability.map((b) => (
              <tr key={b.bin}><td>{b.bin}</td><td className="num">{b.n}</td><td className="num">{pct(b.mean_score)}</td><td className="num">{pct(b.accuracy)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      )}

      {rep.code_quality && rep.claim_edits && (
        <div className="grid g2" style={{ marginTop: 16 }}>
          <div className="card">
            <h2>Code-level quality</h2>
            <table className="t"><tbody>
              <tr><td>Unsupported codes <span className="muted small">(billed, not in gold)</span></td><td className="num">{pct(rep.code_quality.unsupported_code_rate, 2)}</td></tr>
              <tr><td>Missed codes <span className="muted small">(in gold, not billed)</span></td><td className="num">{pct(rep.code_quality.missed_code_rate, 2)}</td></tr>
              <tr><td>Evidence coverage <span className="muted small">(model codes with a source span, {rep.code_quality.evidence_sample} notes)</span></td><td className="num">{pct(rep.code_quality.evidence_coverage)}</td></tr>
            </tbody></table>
            <p className="muted small">Attention always returns some span, so coverage shows traceability, not that the span is the right one.</p>
          </div>
          <div className="card">
            <h2>Pre-bill claim edits on the test set</h2>
            <table className="t"><tbody>
              <tr><td>Predicted claims the core edits would deny</td><td className="num">{pct(rep.claim_edits.deny_rate_predicted, 2)}</td></tr>
              <tr><td>…of which the codes were wrong vs gold</td><td className="num">{pct(rep.claim_edits.deny_precision_predicted)}</td></tr>
              <tr><td>Gold claims the core edits would deny</td><td className="num">{pct(rep.claim_edits.deny_rate_gold, 2)}</td></tr>
            </tbody></table>
            <p className="muted small">Edits find claims that cannot be billed as built (for example a note documenting both type 1 and type 2
              diabetes). They complement the model&apos;s accuracy rather than measure it: such claims need a provider query.</p>
          </div>
        </div>
      )}

      {rep.automl && (
        <div className="grid g2" style={{ marginTop: 16 }}>
          {typeof rep.automl.blend === "object" && rep.automl.blend && (
            <div className="card">
              <h2>AutoML: extractor blend</h2>
              <p className="muted small">Transformer weight and threshold chosen on dev claim exact match. Selected: weight {rep.automl.blend.blend}, threshold {rep.automl.blend.threshold}.</p>
              <table className="t">
                <thead><tr><th>Transformer weight</th><th className="num">Threshold</th><th className="num">Dev claim exact match</th></tr></thead>
                <tbody>{rep.automl.blend.leaderboard.map((b) => (
                  <tr key={b.blend} style={b.blend === (rep.automl!.blend as { blend: number }).blend ? { fontWeight: 600 } : undefined}>
                    <td>{b.blend}</td><td className="num">{b.threshold}</td><td className="num">{pct(b.claim_exact_match)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
          {rep.automl.router && (
            <div className="card">
              <h2>AutoML: router model</h2>
              <p className="muted small">Each candidate is scored on out-of-fold dev predictions: share of claims it can auto-code at the {pct(r.target_precision, 0)} precision target. Selected: {rep.automl.router.selected}.</p>
              <table className="t">
                <thead><tr><th>Model</th><th className="num">Automation at target</th><th className="num">Average precision</th></tr></thead>
                <tbody>{rep.automl.router.leaderboard.map((m) => (
                  <tr key={m.model} style={m.model === rep.automl!.router!.selected ? { fontWeight: 600 } : undefined}>
                    <td>{m.model}</td><td className="num">{pct(m.automation_at_target)}</td><td className="num">{pct(m.average_precision)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <div className="card" style={{ marginTop: 16 }}>
        <div className="row"><h2 style={{ margin: 0 }}>Per-code results</h2><span className="spacer" /><button onClick={() => setTable(!table)}>{table ? "Hide" : "Show"} table</button></div>
        {table && (
          <table className="t" style={{ marginTop: 10 }}>
            <thead><tr><th>Code</th><th className="num">Support</th><th className="num">Precision</th><th className="num">Recall</th><th className="num">F1</th></tr></thead>
            <tbody>{rep.per_code.map((c) => (
              <tr key={c.code}><td className="mono">{c.code}</td><td className="num">{c.support}</td><td className="num">{pct(c.precision)}</td><td className="num">{pct(c.recall)}</td><td className="num">{pct(c.f1)}</td></tr>
            ))}</tbody>
          </table>
        )}
      </div>
    </>
  );
}

export default function MetricsPage() {
  return <Suspense fallback={<div className="card">Loading…</div>}><Metrics /></Suspense>;
}
