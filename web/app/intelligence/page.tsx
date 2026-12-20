"use client";

// Intelligence dashboard (plan Phase 8 and 15): how the platform is doing in this workspace, one section per
// question, each with the source its figures come from. A measure with no source yet says so instead of a number.
import { useEffect, useState } from "react";
import { api, type Calibration, type Dashboard, type Drift } from "@/lib/api";

const n = (v: unknown, unit = "") => (v === null || v === undefined ? "—" : `${v}${unit}`);

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="card stat">
      <div className="l">{label}</div>
      <div className="v">{value}</div>
      {hint && <div className="muted small">{hint}</div>}
    </div>
  );
}

function Section({ title, source, error, children }: { title: string; source?: string; error?: string; children: React.ReactNode }) {
  return (
    <section style={{ marginBottom: 20 }}>
      <h2 style={{ marginBottom: 2 }}>{title}</h2>
      <p className="muted small" style={{ marginTop: 0 }}>{error ? <span className="badge crit">{error}</span> : `From: ${source}`}</p>
      {!error && children}
    </section>
  );
}

export default function Intelligence() {
  const [d, setD] = useState<Dashboard | null>(null);
  const [err, setErr] = useState("");
  const [drift, setDrift] = useState<Drift | null>(null);
  const [driftErr, setDriftErr] = useState("");
  useEffect(() => { api.dashboard().then(setD).catch((e) => setErr(String(e.message || e))); }, []);
  useEffect(() => { api.drift().then(setDrift).catch((e) => setDriftErr(String(e.message || e))); }, []);
  const [cal, setCal] = useState<Calibration | null>(null);
  const [calMsg, setCalMsg] = useState("");
  useEffect(() => { api.conformal().then((r) => setCal(r.calibration)).catch(() => undefined); }, []);
  const calibrate = () => { setCalMsg("Calibrating…"); api.calibrate(0.9).then((c) => { setCal(c); setCalMsg(""); }).catch((e) => setCalMsg(String(e.message || e))); };
  if (err) return <div className="err" role="alert">{err}</div>;
  if (!d) return <p className="muted">Loading…</p>;
  const { automation: a, quality: q, documentation: doc, us_claims: us, india_claims: ind, model: m, sources: s, alerts: al } = d;
  return (
    <>
      <h1>Intelligence</h1>
      <p className="muted" style={{ maxWidth: 820 }}>{d.note}</p>

      <Section title="Automation and human work" source={a.source} error={a.error}>
        <div className="grid g4">
          <Stat label="Encounters" value={n(a.encounters)} />
          <Stat label="Finalized without a person" value={n(a.automation_rate_pct, "%")} hint={`${n(a.auto_finalized)} of ${n(a.finalized)} finalized`} />
          <Stat label="Touched by a person" value={n(a.human_touch_rate_pct, "%")} />
          <Stat label="Waiting for a coder" value={n(a.waiting_for_coder)} hint={`${n(a.provider_queries_open)} waiting for the provider`} />
        </div>
      </Section>

      <Section title="Coding quality" source={q.source} error={q.error}>
        <div className="grid g4">
          <Stat label="Coder corrections" value={n(q.correction_rate_pct, "%")} hint={`${n(q.coder_corrections)} of ${n(q.coder_reviews)} reviews changed codes`} />
          <Stat label="Blind QA audits" value={n(q.qa_audited)} hint={q.qa_lanes?.auto?.agreement_pct != null ? `auto-coded agreement ${q.qa_lanes.auto.agreement_pct}%` : "no audits yet"} />
          <Stat label="Assurance: serious findings" value={n(q.assurance_hard_rate_pct, "%")} hint={`${n(q.assurance_checked)} auto-coded claims checked in ${q.assurance_week ?? ""}`} />
          <Stat label="AI second opinion disagreed" value={n(q.llm_disagreement_pct, "%")} hint={q.workspace_paused ? "auto-coding paused for the workspace" : q.families_paused?.length ? `paused: ${q.families_paused.join(", ")}` : "no families paused"} />
          <Stat label="Assurance log" value={q.assurance_store === "postgres" ? (q.assurance_store_separated ? "Separated" : "Not separated") : "File"}
                hint={q.assurance_store === "postgres" ? (q.assurance_store_separated ? "the application's database login can only read it" : "in the database, but the application could change it: see QA audit")
                  : "edits would show, but the application could write to it"} />
        </div>
      </Section>

      <Section title="Documentation" source={doc.source} error={doc.error}>
        <div className="grid g4">
          <Stat label="Provider queries sent" value={n(doc.provider_queries_sent)} />
          <Stat label="Answered" value={n(doc.answered)} hint={doc.answer_rate_pct != null ? `${doc.answer_rate_pct}% answered` : undefined} />
        </div>
      </Section>

      <Section title="US claims" source={us.source} error={us.error}>
        <div className="grid g4">
          <Stat label="First-pass acceptance" value={n(us.first_pass_acceptance_pct, "%")} hint={`${n(us.submitted)} submitted`} />
          <Stat label="Denial rate" value={n(us.denial_rate_pct, "%")} />
          <Stat label="Collected of billed" value={n(us.collection_pct, "%")} hint={us.days_to_payment_median != null ? `median ${us.days_to_payment_median} days to payment` : undefined} />
          <Stat label="Appeal success" value="—" hint={us.appeal_success_note} />
        </div>
        {us.denied_amount_by_category && Object.keys(us.denied_amount_by_category).length > 0 && (
          <p className="small">Denied amount by cause: {Object.entries(us.denied_amount_by_category).map(([k, v]) => `${k} ${v}`).join("; ")}</p>
        )}
      </Section>

      <Section title="India TPA desk" source={ind.source} error={ind.error}>
        <div className="grid g4">
          <Stat label="Claims" value={n(ind.claims)} hint={`${n(ind.cashless)} cashless, ${n(ind.reimbursement)} reimbursement`} />
          <Stat label="Within the IRDAI time limit" value={n(ind.within_irdai_limit_pct, "%")} hint={`${n(ind.missed_limit)} missed`} />
          <Stat label="Query rate" value={n(ind.query_rate_pct, "%")} />
          <Stat label="Appeals overturned" value={ind.appealed ? `${n(ind.overturned)} of ${n(ind.appealed)}` : "—"} />
        </div>
      </Section>

      <Section title="Model" source={m.source} error={m.error}>
        <div className="grid g4">
          <Stat label="Live model" value={n(m.live)} hint={`fingerprint ${n(m.fingerprint)}; ${m.promotion === "approval" ? "two-person promotion" : "automatic promotion"}`} />
          <Stat label="Claim accuracy (synthetic test)" value={m.claim_accuracy_synthetic != null ? `${(100 * m.claim_accuracy_synthetic).toFixed(1)}%` : "—"} />
          <Stat label="Automation at target (synthetic test)" value={m.automation_rate_at_target_synthetic != null ? `${(100 * m.automation_rate_at_target_synthetic).toFixed(1)}%` : "—"} />
          <Stat label="Waiting for approval" value={n(m.waiting_for_approval?.length)} hint={`${n(m.releases)} release(s) in the ledger`} />
        </div>
        <p className="small" style={{ marginTop: 8 }}>
          Confidence sets: {cal ? <>{Math.round(cal.coverage * 100)}% coverage, calibrated on {cal.source === "synthetic" ? "synthetic notes" : "coders' decisions"} ({cal.n_codes} codes, {cal.n_notes} notes). {cal.note}</> : "not calibrated yet."}{" "}
          <button className="ghost" onClick={calibrate}>{cal ? "Calibrate again" : "Calibrate"}</button> <span className="muted">{calMsg}</span>
        </p>
      </Section>

      <Section title="Drift" source={drift ? `the last ${drift.recent_days} days against the ${drift.baseline_days} before; ${drift.note}` : "drift monitor"} error={driftErr || undefined}>
        {!drift ? <p className="muted small">Loading…</p> : (
          <div className="grid g4">
            {drift.signals.map((g) => (
              <Stat key={g.key} label={g.label}
                    value={g.status === "not_enough" ? "Not enough yet" : g.status === "ok" ? "Steady" : g.status === "watch" ? "Watch" : "Alert"}
                    hint={g.status === "not_enough" ? g.detail : `${g.measure} ${g.value} (watch ${g.watch}, alert ${g.alert}). ${g.detail}`} />
            ))}
          </div>
        )}
      </Section>

      <Section title="Sources and freshness" source={s.source} error={s.error}>
        <div className="grid g4">
          <Stat label="ICD-10-CM edition today" value={n(s.icd10cm_edition_today)} hint={s.icd10cm_today_loaded ? "loaded" : "NOT loaded: validity is unknown"} />
          <Stat label="Next edition" value={s.next_edition_loaded ? "loaded" : "not loaded"} hint={`loaded: ${(s.icd10cm_editions_loaded ?? []).join(", ")}`} />
          <Stat label="Stale knowledge sources" value={n(s.stale_cubes?.length)} hint={s.stale_cubes?.length ? s.stale_cubes.join(", ") : "all within their dates"} />
          <Stat label="Payer policy rules" value={n(s.policy_rules)} hint={`market ${n(s.market)}`} />
          <Stat label="Database" value={s.database === "postgres" ? "PostgreSQL" : s.database === "sqlite" ? "SQLite files" : "—"}
                hint={s.database === "postgres" ? "encounters, events and paused reviews" : "on the application's disk"} />
          <Stat label="Customer setup in force" value={s.customer_setup ? n(s.customer_setup.provider + s.customer_setup.payer + s.customer_setup.convention) : "—"}
                hint={s.customer_setup ? `${s.customer_setup.provider} providers, ${s.customer_setup.payer} payers, ${s.customer_setup.convention} conventions` : undefined} />
        </div>
      </Section>

      <Section title="Alerts" source={al.source} error={al.error}>
        <div className="grid g4">
          <Stat label="Open alerts" value={n(al.open)} hint={al.critical_open ? `${al.critical_open} critical` : "none critical"} />
        </div>
      </Section>

      <Section title="Revenue opportunities" source={d.revenue_opportunities.source}>
        <p className="small" style={{ maxWidth: 820 }}>{d.revenue_opportunities.note}</p>
      </Section>
    </>
  );
}
