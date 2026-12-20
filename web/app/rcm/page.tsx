"use client";

// US claims: a coded encounter becomes a complete 837P, goes to the clearinghouse, and comes back as 999 / 277CA / 835.
// Denials land in a work list with the action each reason code calls for. The sandbox clearinghouse is a labelled
// simulator until a real clearinghouse account is connected.
import { useCallback, useEffect, useState } from "react";

type Addr = { line: string; city: string; state: string; zip: string };
type Line = { code: string; charge: number; units?: number; modifiers?: string[]; pointers?: number[] };
type Adj = { group: string; reason: string; category: string; text: string; action: string; amount: number; needs_work: boolean };
type Claim = {
  id: string; state: string; patient_control_number: string; encounter_id?: string; service_date: string; total_charge: number;
  paid?: number; patient_responsibility?: number; frequency?: string; replaces?: string; replaced_by?: string; payer_claim_number?: string;
  issues?: string[]; diagnoses?: string[]; lines?: Line[]; payer?: { name: string; payer_id: string } | string; patient?: string;
  subscriber?: { first: string; last: string; member_id: string }; timely_filing?: { status: string; days_left: number | null; deadline?: string };
  adjustments_explained?: Adj[]; work?: { category: string; action: string; reason?: string; text?: string }[];
  files?: { id: string; at: number; direction: string; kind: string }[]; events?: { at: number; kind: string; actor: string; prebill_open?: string[] }[];
  audit?: { bundle_sha256?: string; chart_sha256?: string | null; codes?: string[] } | null; sandbox_scenario?: string;
  eligibility?: { status: string; plan: string | null; benefits: { kind: string; amount: number | null; percent: number | null; period?: string | null }[]; errors: { code: string | null }[]; on: string; source: string };
  last_status?: { statuses: { category: string; status: string | null; group: string; amount: number | null; paid: number | null }[]; source: string };
  write_off_request?: { note: string; by: string; at: number; state?: string } | null; write_off_requested?: boolean;
  closure?: { outcome: string; note: string; by: string; approver?: string | null; at: number } | null;
  prebill?: Prebill;
};
// What to look at before a claim is sent (ml/codingict/rcm/prebill.py). It changes nothing and stops nothing.
type Finding = { id: string; what: string; why?: string; do?: string; refs?: { note?: string } };
type Prebill = { fix: Finding[]; look: Finding[]; not_checked: string[]; summary: string; failed?: boolean };
type Encounter = { id?: string; encounter_id?: string; status?: string; codes?: string[] };

const money = (n?: number | null) => (n == null ? "-" : n.toLocaleString("en-US", { style: "currency", currency: "USD" }));
const STATE: Record<string, [string, string]> = {
  incomplete: ["Missing data", "#a86200"], ready: ["Ready to send", "#3b5bdb"], submitted: ["Sent", "#3b5bdb"],
  accepted: ["File accepted (999)", "#3b5bdb"], acknowledged: ["Payer accepted (277CA)", "#3b5bdb"], rejected_999: ["File rejected (999)", "#b42318"],
  rejected_277: ["Payer rejected (277CA)", "#b42318"], paid: ["Paid", "#1f7a4d"], partially_paid: ["Paid in part", "#a86200"],
  denied: ["Denied", "#b42318"], appealed: ["Appealed", "#a86200"], corrected: ["Replaced by a corrected claim", "#6b7c78"],
  closed: ["Closed", "#6b7c78"], written_off: ["Written off", "#6b7c78"],
};
const EVENT: Record<string, string> = {
  ClaimCreated: "Claim built", ClaimEdited: "Claim edited", Submitted: "Queued for the clearinghouse", SentToClearinghouse: "Sent to the clearinghouse",
  SendOutcomeUnknown: "No answer from the clearinghouse", SendRetry: "Will retry", SendFailed: "Sending failed", SendResolved: "Resolved by a person",
  Ack999: "999 received", Ack277CA: "277CA received", Remittance835: "835 remittance received", Corrected: "Replaced by a corrected claim",
  Appealed: "Appeal sent", Closed: "Closed", WriteOffRequested: "Write-off asked for", WriteOffRejected: "Write-off rejected", EligibilityChecked: "Eligibility checked", QueuedForEhr: "Queued for the EHR (FHIR)", StatusChecked: "Claim status asked",
};
// A pre-bill finding in a few words, for the history line that says what was still open when a claim was sent.
const OPEN: Record<string, string> = {
  dx_not_coded: "a diagnosis that was not coded for the encounter", dx_left_out: "a coded diagnosis left off the claim",
  visit_level_differs: "another visit level than was coded", visit_not_billed: "the coded visit not billed",
  encounter_recoded: "the encounter coded again since", date_differs: "another date than the encounter was coded for",
  dx_no_line: "a diagnosis that no line points at", line_repeated: "the same service on two lines",
  possible_duplicate: "the same visit on another claim", eligibility_not_checked: "coverage not checked",
  eligibility_inactive: "coverage not active on the day", eligibility_unknown: "coverage not confirmed",
  eligibility_other_date: "coverage checked for another day", not_covered_dx: "a line with no diagnosis its coverage policy lists", mod25_alone: "modifier 25 with no procedure on the claim", mod_side_not_in_note: "a side modifier the note does not state", mod_distinct_not_in_note: "a distinct-service modifier the note does not support", mod_ga_no_abn: "GA with no ABN in the note", service_not_billed: "a service in the note that is not billed",
};

async function call<T>(path: string, body?: unknown, method?: string): Promise<T> {
  const res = await fetch(`/api${path}`, { method: method ?? (body === undefined ? "GET" : "POST"), cache: "no-store",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  const j = await res.json().catch(() => null);
  if (!res.ok) throw new Error(typeof j?.detail === "string" ? j.detail : `The server answered ${res.status}.`);
  return j as T;
}

export default function RcmPage() {
  const [list, setList] = useState<Claim[]>([]);
  const [sel, setSel] = useState<Claim | null>(null);
  const [m, setM] = useState<Record<string, unknown> | null>(null);
  const [scen, setScen] = useState<Record<string, string>>({});
  const [scenario, setScenario] = useState("paid");
  const [encs, setEncs] = useState<Encounter[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [view, setView] = useState<{ title: string; text: string } | null>(null);
  const [inbound, setInbound] = useState("");
  const [inboundResult, setInboundResult] = useState<string | null>(null);
  const [words, setWords] = useState("");
  const [packet, setPacket] = useState("");
  const [dxEdit, setDxEdit] = useState("");
  const [iq, setIq] = useState<{ eligibility: Record<string, string>; status: Record<string, string> }>({ eligibility: {}, status: {} });
  const [eligScen, setEligScen] = useState("active");
  const [statScen, setStatScen] = useState("pending");
  const [silent, setSilent] = useState<{ id: string; pcn: string; days: number; state: string; total_charge: number }[]>([]);
  const [f, setF] = useState({ encounter_id: "", diagnoses: "", cpt: "99213", charge: "120", service_date: new Date(Date.now() - 86400000 * 3).toISOString().slice(0, 10),
    provider: "", npi: "", tax_id: "", p_line: "", p_city: "", p_state: "", p_zip: "",
    first: "", last: "", member_id: "", dob: "", sex: "F", s_line: "", s_city: "", s_state: "", s_zip: "", payer: "", payer_id: "", pos: "11" });

  const load = useCallback(async () => {
    setList(await call<Claim[]>("/rcm/claims").catch(() => []));
    setM(await call<Record<string, unknown>>("/rcm/metrics").catch(() => null));
    setSilent(await call<typeof silent>("/rcm/silent?days=30").catch(() => []));
  }, []);
  useEffect(() => {
    load();
    call<Record<string, string>>("/rcm/sandbox/scenarios").then(setScen).catch(() => {});
    call<typeof iq>("/rcm/inquiry-scenarios").then(setIq).catch(() => {});
    call<{ items: Encounter[] }>("/encounters?status=finalized&limit=50").then((r) => setEncs(r.items ?? [])).catch(() => {});
    const pre = new URLSearchParams(window.location.search).get("encounter");
    if (pre) setF((x) => ({ ...x, encounter_id: pre }));
  }, [load]);

  async function act(fn: () => Promise<Claim>) {
    setBusy(true); setErr(null);
    try { const c = await fn(); setSel(c); setWords(""); await load(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  const open = (id: string) => act(() => call<Claim>(`/rcm/claims/${id}`));

  async function synthetic() {
    const s = await call<{ billing_provider: { name: string; npi: string; tax_id: string; address: Addr }; subscriber: { first: string; last: string; member_id: string; dob: string; sex: string; address: Addr }; payer: { name: string; payer_id: string } }>("/rcm/synthetic-details");
    setF((x) => ({ ...x, provider: s.billing_provider.name, npi: s.billing_provider.npi, tax_id: s.billing_provider.tax_id,
      p_line: s.billing_provider.address.line, p_city: s.billing_provider.address.city, p_state: s.billing_provider.address.state, p_zip: s.billing_provider.address.zip,
      first: s.subscriber.first, last: s.subscriber.last, member_id: s.subscriber.member_id, dob: s.subscriber.dob, sex: s.subscriber.sex,
      s_line: s.subscriber.address.line, s_city: s.subscriber.address.city, s_state: s.subscriber.address.state, s_zip: s.subscriber.address.zip,
      payer: s.payer.name, payer_id: s.payer.payer_id, diagnoses: x.diagnoses || (x.encounter_id ? "" : "J06.9") }));
  }

  function create() {
    const dx = f.diagnoses.split(/[,\s]+/).map((d) => d.trim().toUpperCase()).filter(Boolean);
    const body: Record<string, unknown> = {
      billing_provider: { name: f.provider, npi: f.npi, tax_id: f.tax_id, address: { line: f.p_line, city: f.p_city, state: f.p_state, zip: f.p_zip } },
      subscriber: { first: f.first, last: f.last, member_id: f.member_id, dob: f.dob, sex: f.sex, address: { line: f.s_line, city: f.s_city, state: f.s_state, zip: f.s_zip } },
      payer: { name: f.payer, payer_id: f.payer_id }, service_date: f.service_date, place_of_service: f.pos,
    };
    if (f.encounter_id) { body.encounter_id = f.encounter_id; body.em_charge = Number(f.charge); if (dx.length) body.diagnoses = dx; }
    else { body.diagnoses = dx; body.lines = [{ code: f.cpt.trim().toUpperCase(), charge: Number(f.charge), units: 1, pointers: dx.slice(0, 4).map((_, i) => i + 1) }]; }
    act(() => call<Claim>("/rcm/claims", body));
  }

  const tf = (c: Claim) => c.timely_filing?.status === "at_risk" ? `${c.timely_filing.days_left} days to file` : c.timely_filing?.status === "expired" ? "filing limit passed" : "";
  const field = (k: keyof typeof f, label: string, w = 140) => (
    <label className="field" style={{ minWidth: w }}><span>{label}</span><input value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>);

  return (
    <div className="grid" style={{ maxWidth: 1180 }}>
      <div>
        <h1>US claims</h1>
        <p className="muted">A coded encounter becomes a complete 837P professional claim. It goes to the clearinghouse, and the 999, 277CA and 835 that come back are read and matched. Denials go to a work list with the action each reason code calls for. The clearinghouse here is a labelled sandbox until a real account is connected; synthetic data only.</p>
      </div>
      {m && (m.claims as number) > 0 && (() => {
        const ar = m.open_ar_by_age as Record<string, number>;
        return (
          <section className="card" aria-label="Revenue cycle measures">
            <div className="row" style={{ gap: 26, alignItems: "flex-start" }}>
              <div><div className="muted small">Clean claim rate (first pass)</div><strong style={{ fontSize: 20 }}>{m.clean_claim_rate_pct == null ? "-" : `${m.clean_claim_rate_pct}%`}</strong> <span className="muted small">of {String(m.submitted)}</span></div>
              <div><div className="muted small">Denial rate</div><strong style={{ fontSize: 20 }}>{m.denial_rate_pct == null ? "-" : `${m.denial_rate_pct}%`}</strong> <span className="muted small">of {String(m.adjudicated)}</span></div>
              <div><div className="muted small">Paid of billed</div><strong style={{ fontSize: 20 }}>{m.collection_pct == null ? "-" : `${m.collection_pct}%`}</strong> <span className="muted small">{money(m.paid as number)}</span></div>
              <div><div className="muted small">Days to payment, median</div><strong style={{ fontSize: 20 }}>{m.days_to_payment_median == null ? "-" : String(m.days_to_payment_median)}</strong></div>
              <div><div className="muted small">Open A/R by age of service</div><span className="small">{Object.entries(ar).map(([k, v]) => `${k}: ${money(v)}`).join(" · ")}</span></div>
              <div><div className="muted small">Timely filing at risk</div><strong style={{ fontSize: 20, color: (m.timely_filing_at_risk as number) ? "#b42318" : undefined }}>{String(m.timely_filing_at_risk)}</strong></div>
            </div>
            <p className="muted small" style={{ margin: "8px 0 0" }}>{String(m.note)}</p>
          </section>
        );
      })()}
      {err && <div className="err" role="alert">{err}</div>}
      <div className="grid g2" style={{ alignItems: "start" }}>
        <section className="card grid">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>New claim</h2>
            <button className="ghost" onClick={synthetic}>Use synthetic details</button>
          </div>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            <label className="field" style={{ minWidth: 220 }}><span>Coded encounter</span>
              <select value={f.encounter_id} onChange={(e) => setF({ ...f, encounter_id: e.target.value })}>
                <option value="">None: enter diagnoses and a code</option>
                {encs.map((e) => { const id = e.encounter_id ?? e.id ?? ""; return <option key={id} value={id}>{id}</option>; })}
              </select></label>
            {field("diagnoses", f.encounter_id ? "Diagnoses (blank = from the encounter)" : "Diagnoses (ICD-10-CM)", 200)}
            {!f.encounter_id && field("cpt", "Procedure code", 100)}
            {field("charge", f.encounter_id ? "E/M charge ($)" : "Charge ($)", 90)}
            <label className="field"><span>Date of service</span><input type="date" value={f.service_date} onChange={(e) => setF({ ...f, service_date: e.target.value })} /></label>
            {field("pos", "Place of service", 60)}
          </div>
          <details>
            <summary className="small">Provider, patient and payer {f.npi ? `(${f.provider}; ${f.first} ${f.last}; ${f.payer})` : "(empty: use synthetic details or fill in)"}</summary>
            <div className="row" style={{ gap: 10, flexWrap: "wrap", marginTop: 8 }}>
              {field("provider", "Billing provider", 200)}{field("npi", "NPI", 110)}{field("tax_id", "Tax ID", 110)}
              {field("p_line", "Address", 160)}{field("p_city", "City", 110)}{field("p_state", "State", 50)}{field("p_zip", "ZIP", 70)}
              {field("first", "Patient first", 110)}{field("last", "Last", 110)}{field("member_id", "Member ID", 110)}{field("dob", "Birth date (YYYY-MM-DD)", 140)}{field("sex", "Sex", 40)}
              {field("s_line", "Address", 160)}{field("s_city", "City", 110)}{field("s_state", "State", 50)}{field("s_zip", "ZIP", 70)}
              {field("payer", "Payer", 200)}{field("payer_id", "Payer ID", 90)}
            </div>
          </details>
          <div className="row"><button className="primary" disabled={busy} onClick={create}>Build claim</button></div>

          <h2 style={{ margin: "8px 0 0" }}>Claims</h2>
          <table className="t">
            <thead><tr><th>Claim</th><th>Patient</th><th>Service</th><th>State</th><th style={{ textAlign: "right" }}>Billed</th><th style={{ textAlign: "right" }}>Paid</th></tr></thead>
            <tbody>
              {list.map((c) => (
                <tr key={c.id} className={`click ${sel?.id === c.id ? "sel" : ""}`} onClick={() => open(c.id)}>
                  <td className="mono small">{c.patient_control_number}{c.frequency === "7" && <div className="muted">corrected</div>}</td>
                  <td>{c.patient}<div className="muted small">{typeof c.payer === "string" ? c.payer : c.payer?.name}</div></td>
                  <td className="small">{c.service_date}{tf(c) && <div style={{ color: "#b42318" }}>{tf(c)}</div>}</td>
                  <td style={{ color: STATE[c.state]?.[1] }}>{STATE[c.state]?.[0] ?? c.state}{c.write_off_requested && <div className="small" style={{ color: "#a86200" }}>write-off to approve</div>}</td>
                  <td style={{ textAlign: "right" }}>{money(c.total_charge)}</td><td style={{ textAlign: "right" }}>{c.paid != null ? money(c.paid) : ""}</td>
                </tr>))}
              {!list.length && <tr><td colSpan={6} className="muted">No claims yet. Pick a coded encounter or enter a diagnosis, add synthetic details, and build one.</td></tr>}
            </tbody>
          </table>

          {silent.length > 0 && <>
            <h2 style={{ margin: "8px 0 0" }}>No answer for 30 days</h2>
            <ul className="small" style={{ margin: 0 }}>{silent.map((x) => <li key={x.id}><button className="ghost" style={{ padding: "1px 8px" }} onClick={() => open(x.id)}>{x.pcn}</button> {x.days} days, {money(x.total_charge)}: ask the payer for its status</li>)}</ul>
          </>}
          <h2 style={{ margin: "8px 0 0" }}>Responses from the clearinghouse</h2>
          <textarea rows={3} value={inbound} onChange={(e) => setInbound(e.target.value)} placeholder="Paste a 999, 277CA or 835 file" aria-label="Inbound X12" />
          <div className="row"><button disabled={busy || inbound.length < 106} onClick={async () => {
            setBusy(true); setErr(null);
            try { const r = await call<{ type: string; applied: string[]; unmatched: unknown[] }>("/rcm/inbound", { text: inbound }); setInboundResult(`${r.type}: matched ${r.applied.length} claim(s), ${r.unmatched.length} not matched`); setInbound(""); await load(); }
            catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
          }}>Read file</button>{inboundResult && <span className="small" role="status">{inboundResult}</span>}</div>
        </section>

        {sel && (
          <section className="card grid" aria-live="polite">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h2 style={{ margin: 0 }}>{sel.subscriber ? `${sel.subscriber.first} ${sel.subscriber.last}` : sel.patient_control_number}</h2>
              <span style={{ color: STATE[sel.state]?.[1], fontWeight: 600 }}>{STATE[sel.state]?.[0] ?? sel.state}</span>
            </div>
            <div className="muted small">Claim {sel.patient_control_number}{sel.payer_claim_number ? ` · payer claim ${sel.payer_claim_number}` : ""} · {typeof sel.payer === "string" ? sel.payer : sel.payer?.name} · service {sel.service_date}{sel.timely_filing?.deadline ? ` · file by ${sel.timely_filing.deadline}` : ""}{sel.replaces ? ` · replaces ${sel.replaces}` : ""}</div>
            <div className="row" style={{ gap: 22 }}>
              <div><div className="muted small">Billed</div><strong>{money(sel.total_charge)}</strong></div>
              {sel.paid != null && <div><div className="muted small">Paid</div><strong style={{ fontSize: 20 }}>{money(sel.paid)}</strong></div>}
              {sel.patient_responsibility != null && <div><div className="muted small">Patient owes</div><strong>{money(sel.patient_responsibility)}</strong></div>}
            </div>
            <div className="small">Diagnoses: {(sel.diagnoses ?? []).join(", ")} · Services: {(sel.lines ?? []).map((l) => `${l.code}${l.modifiers?.length ? "-" + l.modifiers.join("-") : ""} ${money(l.charge)}`).join(", ")}</div>
            {!!sel.issues?.length && <div className="err" role="status"><strong>Missing before it can be sent:</strong><ul style={{ margin: "4px 0 0" }}>{sel.issues.map((i) => <li key={i}>{i}</li>)}</ul></div>}
            {sel.prebill && (
              <div className="grid" style={{ gap: 6 }} role="status">
                <h3 style={{ margin: "4px 0 0" }}>Before sending</h3>
                <div className="small">{sel.prebill.failed ? sel.prebill.summary : sel.prebill.look.length ? `${sel.prebill.look.length} to look at. Nothing here stops the claim: you decide.` : "Nothing to look at."}</div>
                {!!sel.prebill.look.length && (
                  <ul className="small" style={{ margin: 0 }}>{sel.prebill.look.map((x, i) => (
                    <li key={`${x.id}-${i}`}><strong>{x.what}</strong> {x.why} <span className="muted">{x.do}</span>
                      {x.refs?.note && <div className="muted">In the note: “{x.refs.note}”</div>}</li>))}</ul>
                )}
                <details className="small muted"><summary>What this check does not look at</summary>
                  <ul style={{ margin: "4px 0 0" }}>{sel.prebill.not_checked.map((n) => <li key={n}>{n}</li>)}</ul></details>
              </div>
            )}

            <div className="row small">
              <select value={eligScen} onChange={(e) => setEligScen(e.target.value)} aria-label="Eligibility sandbox answer">{Object.entries(iq.eligibility).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
              <button className="ghost" disabled={busy} onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/eligibility`, { sandbox_scenario: eligScen }))}>Check eligibility (270/271)</button>
              {["submitted", "accepted", "acknowledged", "appealed"].includes(sel.state) && <>
                <select value={statScen} onChange={(e) => setStatScen(e.target.value)} aria-label="Status sandbox answer">{Object.entries(iq.status).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
                <button className="ghost" disabled={busy} onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/status`, { sandbox_scenario: statScen }))}>Ask claim status (276/277)</button>
              </>}
            </div>
            {sel.eligibility && (
              <div className={sel.eligibility.status === "active" ? "card" : "err"} style={{ padding: 10 }}>
                <strong>Eligibility on {sel.eligibility.on}: {sel.eligibility.status}</strong>{sel.eligibility.plan ? ` · ${sel.eligibility.plan}` : ""} <span className="muted small">({sel.eligibility.source})</span>
                {!!sel.eligibility.benefits.filter((b) => b.amount != null || b.percent != null).length && (
                  <div className="small">{sel.eligibility.benefits.filter((b) => b.amount != null || b.percent != null).map((b) => `${b.kind}${b.period === "29" ? " left" : ""}: ${b.amount != null ? money(b.amount) : `${(b.percent ?? 0) * 100}%`}`).join(" · ")}</div>)}
                {sel.eligibility.status !== "active" && <div className="small">Confirm coverage with the patient or payer before sending the claim.</div>}
              </div>
            )}
            {sel.last_status && <div className="small"><strong>Claim status:</strong> {sel.last_status.statuses.map((x) => `${x.group} (${x.category}${x.status ? ":" + x.status : ""})${x.paid != null ? `, paid ${money(x.paid)}` : ""}`).join("; ")} <span className="muted">({sel.last_status.source})</span></div>}
            {["ready", "rejected_999", "rejected_277"].includes(sel.state) && (
              <div className="row">
                <label className="field" style={{ minWidth: 260 }}><span>Sandbox answer (simulator)</span>
                  <select value={scenario} onChange={(e) => setScenario(e.target.value)}>{Object.entries(scen).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
                <button className="primary" disabled={busy} onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/submit`, { sandbox_scenario: scenario }))}>{sel.state === "ready" ? "Send claim" : "Send again"}</button>
              </div>
            )}

            {!!sel.adjustments_explained?.length && (
              <div>
                <h3 style={{ margin: "4px 0" }}>What the payer adjusted</h3>
                <table className="t small">
                  <thead><tr><th>Code</th><th>Meaning</th><th style={{ textAlign: "right" }}>Amount</th><th>Next step</th></tr></thead>
                  <tbody>{sel.adjustments_explained.map((a, i) => (
                    <tr key={i}><td className="mono">{a.group}-{a.reason}</td><td>{a.text}</td><td style={{ textAlign: "right" }}>{money(a.amount)}</td><td className={a.needs_work ? "" : "muted"}>{a.action}</td></tr>))}
                  </tbody>
                </table>
              </div>
            )}

            {!!sel.work?.length && !["corrected", "closed", "written_off"].includes(sel.state) && (
              <div className="grid" style={{ gap: 8 }}>
                <h3 style={{ margin: "4px 0 0" }}>Work to do</h3>
                <ul className="small" style={{ margin: 0 }}>{sel.work.map((w, i) => <li key={i}><strong>{w.category.replace("_", " ")}</strong>{w.reason ? ` (${w.reason})` : ""}: {w.action}</li>)}</ul>
                {["denied", "partially_paid", "paid"].includes(sel.state) && (
                  <div className="row small">
                    <input placeholder="Corrected diagnoses, comma separated (blank = same)" value={dxEdit} onChange={(e) => setDxEdit(e.target.value)} style={{ flex: 1 }} />
                    <input placeholder="What was corrected" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                    <button disabled={busy || !words} onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/corrected`, { reason: words, changes: dxEdit ? { diagnoses: dxEdit.split(/[,\s]+/).filter(Boolean).map((d) => d.toUpperCase()) } : {} }))}>Make corrected claim</button>
                  </div>
                )}
                {["denied", "partially_paid"].includes(sel.state) && (
                  <div className="grid" style={{ gap: 6 }}>
                    <div className="row"><button disabled={busy} onClick={async () => { try { setPacket((await call<{ text: string }>(`/rcm/claims/${sel.id}/appeal-packet`)).text); } catch (e) { setErr((e as Error).message); } }}>Draft appeal</button></div>
                    {packet && <><textarea rows={8} value={packet} onChange={(e) => setPacket(e.target.value)} aria-label="Appeal letter" />
                      <div className="row"><button className="primary" disabled={busy} onClick={() => { act(() => call<Claim>(`/rcm/claims/${sel.id}/appeal`, { text: packet })); setPacket(""); }}>Record appeal as sent</button></div></>}
                  </div>
                )}
              </div>
            )}
            {!["corrected", "closed", "written_off", "incomplete", "ready"].includes(sel.state) && (sel.write_off_request ? (
              <div className="grid" style={{ gap: 6 }}>
                <div className="small"><strong>A write-off is waiting for approval.</strong> {sel.write_off_request.by} asked: {sel.write_off_request.note}</div>
                <div className="muted small">Someone other than {sel.write_off_request.by} must approve it. The claim stays as it is until then.</div>
                <div className="row small">
                  <button className="primary" disabled={busy} onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/write-off/approve`, {}))}>Approve write-off</button>
                  <input placeholder="Reason to reject" aria-label="Reason to reject the write-off" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                  <button disabled={busy || words.trim().length < 3} onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/write-off/reject`, { reason: words }))}>Reject</button>
                </div>
              </div>
            ) : (
              <div className="row small">
                <input placeholder="Reason to close or write off" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                <button disabled={busy || !words} onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/close`, { outcome: "closed", note: words }))}>Close</button>
                <button disabled={busy || !words} title="A second person approves it" onClick={() => act(() => call<Claim>(`/rcm/claims/${sel.id}/close`, { outcome: "written_off", note: words }))}>Ask for write-off</button>
              </div>
            ))}
            {sel.closure && ["closed", "written_off"].includes(sel.state) && (
              <div className="muted small">
                {sel.state === "written_off" ? "Written off" : "Closed"}: {sel.closure.note} (asked by {sel.closure.by}{sel.closure.approver ? `, approved by ${sel.closure.approver}` : ""})
              </div>
            )}

            {!["incomplete"].includes(sel.state) && (
              <div className="row small"><button className="ghost" disabled={busy} onClick={async () => {
                setBusy(true); setErr(null);
                try { const r = await call<Claim & { ehr_configured: boolean }>(`/rcm/claims/${sel.id}/ehr`, {}); setSel(r); if (!r.ehr_configured) setErr("Queued: no EHR connection is set up yet (EHR_FHIR_URL). It will go out once it is."); await load(); }
                catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
              }}>Write back to the EHR (FHIR)</button></div>
            )}
            {!!sel.files?.length && (
              <div className="small">Files: {sel.files.map((x) => (
                <button key={x.id} className="ghost" style={{ padding: "1px 8px", marginRight: 6 }} onClick={async () => setView({ title: `${x.direction === "out" ? "Sent" : "Received"}: ${x.kind}`, text: (await call<{ text: string }>(`/rcm/files/${x.id}`)).text })}>{x.direction === "out" ? "→" : "←"} {x.kind}</button>))}</div>
            )}
            {view && <div><div className="row" style={{ justifyContent: "space-between" }}><strong className="small">{view.title}</strong><button className="ghost" style={{ padding: "1px 8px" }} onClick={() => setView(null)}>Close</button></div>
              <pre className="small" style={{ whiteSpace: "pre-wrap", background: "#f6f7f4", padding: 10, borderRadius: 6, maxHeight: 280, overflow: "auto", margin: 0 }}>{view.text}</pre></div>}
            {sel.audit?.bundle_sha256 && <div className="muted small">Audit bundle {sel.audit.bundle_sha256.slice(0, 16)}… (chart, codes, model, flow, file hash)</div>}

            <h3 style={{ margin: "6px 0 0" }}>History</h3>
            <table className="t small"><tbody>{(sel.events ?? []).map((e, i) => (
              <tr key={i}><td style={{ whiteSpace: "nowrap" }}>{new Date(e.at * 1000).toLocaleString()}</td><td>{EVENT[e.kind] ?? e.kind}{!!e.prebill_open?.length && <div className="muted">Sent with this still to look at: {e.prebill_open.map((id) => OPEN[id] ?? id).join("; ")}</div>}</td><td className="muted">{e.actor}</td></tr>))}
            </tbody></table>
          </section>
        )}
      </div>
    </div>
  );
}
