"use client";

// Cashless claims (India): pre-authorisation, enhancement, final bill at discharge, settlement.
// The server prepares every figure; a person approves and settles, and never the person who raised the request.
import { useCallback, useEffect, useState } from "react";

type Ev = { at: number; kind: string; actor: string | null; [k: string]: unknown };
type Claim = {
  id: string; state: string; route?: "cashless" | "reimbursement"; patient: string; hospital: string; policy_id: string; diagnosis?: string; estimate: number;
  approved_total: number; sum_insured_left?: number; proposed_settlement?: number; settled_amount?: number; patient_share?: number;
  notes?: string[]; discharge_notes?: string[]; policy_estimate?: { payable: number; billed: number };
  final_bill?: { checks: { findings: string[] }; risk: { code: string; what: string; rule_out_first: string }[] };
  documents?: { route: string; complete: boolean; missing: string[]; items: { doc: string; label: string; received: boolean; file: string | null }[] };
  documents_requested?: { missing: string[]; remind_on: string };
  letter?: { text: string; remind_on: string };
  events?: Ev[]; clock?: Clock | null; clocks?: Clock[]; waiting_period_blocking?: boolean;
  eligibility?: { findings: { rule: string; clause: string; status: string; detail: string }[]; blocking: boolean; advice: string };
};
type Clock = { clock: string; label: string; started: number; due: number; limit_minutes: number; stopped: number | null;
  minutes_used: number; minutes_left: number | null; status: "running" | "due_soon" | "overdue" | "met" | "breached" };
type Timeliness = { decided: number; on_time: number; on_time_pct: number | null; overdue_now: number; breached: number; source: string };
type Policy = { id: string; source: string | null; synthetic: boolean };

const CLOCK: Record<Clock["status"], [string, string]> = {
  running: ["on time", "#1f7a4d"], due_soon: ["due soon", "#a86200"], overdue: ["over the limit", "#b42318"],
  met: ["within the limit", "#1f7a4d"], breached: ["missed the limit", "#b42318"],
};
function left(c: Clock, now: number) {
  const m = Math.round((c.due - now) / 60);
  if (c.stopped) return `${c.minutes_used} of ${c.limit_minutes} min used`;
  return m >= 0 ? `${m} min left of ${c.limit_minutes}` : `${-m} min over ${c.limit_minutes}`;
}
function ClockTag({ c, now }: { c?: Clock | null; now: number }) {
  if (!c) return <span className="muted small">no clock running</span>;
  const live: Clock["status"] = c.stopped ? c.status : now > c.due ? "overdue" : (now - c.started) >= 0.75 * c.limit_minutes * 60 ? "due_soon" : "running";
  return <span style={{ color: CLOCK[live][1], fontWeight: 600 }} title={`IRDAI limit: ${c.limit_minutes} minutes`}>{c.label}: {left(c, now)}</span>;
}
const money = (n?: number | null) => (n ?? 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const STATE: Record<string, [string, string]> = {
  requested: ["Pre-auth requested", "#a86200"], approved: ["Approved", "#1f7a4d"], enhancement_requested: ["Enhancement requested", "#a86200"],
  discharged: ["Final bill in, to settle", "#3b5bdb"], query: ["Query to hospital", "#a86200"], settled: ["Settled", "#1f7a4d"], denied: ["Denied", "#b42318"],
};
const EVENT: Record<string, string> = {
  PreauthRequested: "Pre-auth requested", PreauthApproved: "Pre-auth approved", EnhancementRequested: "Enhancement requested",
  EnhancementApproved: "Enhancement approved", FinalBillSubmitted: "Final bill submitted", DocumentReceived: "Document received", DocumentsRequested: "Missing documents requested", ReimbursementSubmitted: "Reimbursement claim submitted", Settled: "Settled", QueryRaised: "Query raised", Denied: "Denied",
};
const DEMO_BILL = `SYNTHETIC DEMO DATA - not a real patient
Demo Hospital (fictional)
Date of Admission: 11/11/2026
Date of Discharge: 14/11/2026
Diagnosis: type 2 diabetes mellitus E11.9, essential hypertension I10
Room Rent (3 days) 13,500.00
Consultation fees 2,500.00
Pharmacy 8,750.00
Pathology and X-ray 1,650.00
Surgeon Fees 18,000.00
CGST/SGST 5% 2,220.00
Grand Total 46,620.00`;

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api${path}`, { method: body === undefined ? "GET" : "POST", cache: "no-store",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!res.ok) {
    const j = await res.json().catch(() => null);
    throw new Error(typeof j?.detail === "string" ? j.detail : `The server answered ${res.status}.`);
  }
  return res.json();
}

export default function TpaPage() {
  const [list, setList] = useState<Claim[]>([]);
  const [sel, setSel] = useState<Claim | null>(null);
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState({ patient: "Demo Patient 1", hospital: "Demo Hospital (fictional)", policy_id: "", diagnosis: "Type 2 diabetes with hypertension, inpatient control", estimate: "30000", planned_days: "3" });
  const [amt, setAmt] = useState("");
  const [words, setWords] = useState("");
  const [clause, setClause] = useState("");
  const [bill, setBill] = useState("");
  const [mode, setMode] = useState<"cashless" | "reimbursement">("cashless");
  const [rbill, setRbill] = useState("");
  const [admission, setAdmission] = useState(() => new Date().toISOString().slice(0, 10));
  const [times, setTimes] = useState<Timeliness | null>(null);
  const [reminders, setReminders] = useState<{ id: string; patient: string; missing: string[] }[]>([]);
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => { const t = setInterval(() => setNow(Date.now() / 1000), 30_000); return () => clearInterval(t); }, []);

  const load = useCallback(async () => {
    setList(await call<Claim[]>("/tpa/claims").catch(() => []));
    setTimes(await call<Timeliness>("/tpa/timeliness").catch(() => null));
    setReminders(await call<{ id: string; patient: string; missing: string[] }[]>("/tpa/reminders").catch(() => []));
  }, []);
  useEffect(() => {
    load();
    call<Policy[]>("/policies").then((p) => { setPolicies(p); if (p[0]) setF((x) => ({ ...x, policy_id: x.policy_id || p[0].id })); }).catch(() => {});
  }, [load]);

  async function act(fn: () => Promise<Claim>) {
    setBusy(true); setErr(null);
    try { const c = await fn(); setSel(c); setAmt(""); setWords(""); setClause(""); await load(); }
    catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }
  const open = (id: string) => act(() => call<Claim>(`/tpa/claims/${id}`));
  const go = (action: string, body: unknown) => sel && act(() => call<Claim>(`/tpa/claims/${sel.id}/${action}`, body));

  return (
    <div className="grid" style={{ maxWidth: 1080 }}>
      <div>
        <h1>Cashless claims</h1>
        <p className="muted">Pre-authorisation, enhancement, final bill and settlement for an Indian TPA desk. The system prepares every figure from the policy and the bill; a person approves and settles, and never the person who raised the request. Synthetic policies and bills only.</p>
      </div>
      {times && (
        <div className="card row" style={{ gap: 28 }} title={times.source}>
          <div><div className="muted small">Decided within the IRDAI limit</div><strong style={{ fontSize: 20 }}>{times.on_time_pct == null ? "none yet" : `${times.on_time_pct}%`}</strong> <span className="muted small">{times.on_time} of {times.decided}</span></div>
          <div><div className="muted small">Over the limit now</div><strong style={{ fontSize: 20, color: times.overdue_now ? "#b42318" : undefined }}>{times.overdue_now}</strong></div>
          <div><div className="muted small">Missed the limit</div><strong style={{ fontSize: 20 }}>{times.breached}</strong></div>
          <div><div className="muted small">Document reminders due</div><strong style={{ fontSize: 20, color: reminders.length ? "#a86200" : undefined }}>{reminders.length}</strong>{reminders.length > 0 && <div className="small">{reminders.map((r) => r.patient).join(", ")}</div>}</div>
          <div className="muted small" style={{ maxWidth: 360 }}>Limits: 1 hour to decide a cashless request or enhancement, 3 hours for final authorisation at discharge (IRDAI, May 2024). A query to the hospital does not stop the clock.</div>
        </div>
      )}
      {err && <div className="err" role="alert">{err}</div>}
      <div className="grid g2" style={{ alignItems: "start" }}>
        <section className="card grid">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>{mode === "cashless" ? "New pre-authorisation" : "New reimbursement claim"}</h2>
            <div className="row" role="group" aria-label="Claim route">
              <button className={mode === "cashless" ? "primary" : ""} aria-pressed={mode === "cashless"} onClick={() => setMode("cashless")}>Cashless</button>
              <button className={mode === "reimbursement" ? "primary" : ""} aria-pressed={mode === "reimbursement"} onClick={() => setMode("reimbursement")}>Reimbursement</button>
            </div>
          </div>
          {mode === "reimbursement" && <p className="muted small" style={{ margin: 0 }}>The patient paid the hospital and now claims from the insurer: no pre-auth and no hour limit. The claim is assessed from the bills and needs the reimbursement documents, including bank details.</p>}
          <div className="grid g2">
            <label className="field"><span>Patient</span><input value={f.patient} onChange={(e) => setF({ ...f, patient: e.target.value })} /></label>
            <label className="field"><span>Hospital</span><input value={f.hospital} onChange={(e) => setF({ ...f, hospital: e.target.value })} /></label>
            <label className="field"><span>Policy</span>
              <select value={f.policy_id} onChange={(e) => setF({ ...f, policy_id: e.target.value })}>
                {policies.map((p) => <option key={p.id} value={p.id}>{p.source ?? p.id}{p.synthetic ? " (synthetic)" : ""}</option>)}
              </select></label>
            <label className="field"><span>Admission date</span><input type="date" value={admission} onChange={(e) => setAdmission(e.target.value)} /></label>
            {mode === "cashless"
              ? <label className="field"><span>Estimate (INR)</span><input inputMode="decimal" value={f.estimate} onChange={(e) => setF({ ...f, estimate: e.target.value })} /></label>
              : <label className="field"><span>Days in hospital</span><input inputMode="numeric" value={f.planned_days} onChange={(e) => setF({ ...f, planned_days: e.target.value })} /></label>}
          </div>
          <label className="field"><span>Diagnosis and planned treatment</span><input value={f.diagnosis} onChange={(e) => setF({ ...f, diagnosis: e.target.value })} /></label>
          {mode === "cashless" ? (
            <div className="row"><button className="primary" disabled={busy || !f.policy_id} onClick={() => act(() => call<Claim>("/tpa/claims", {
              patient: f.patient, hospital: f.hospital, policy_id: f.policy_id, diagnosis: f.diagnosis, estimate: Number(f.estimate), planned_days: Number(f.planned_days) || null, admission_date: admission || null }))}>Request pre-auth</button></div>
          ) : (
            <>
              <textarea rows={5} value={rbill} onChange={(e) => setRbill(e.target.value)} placeholder="Paste the hospital's final bill" aria-label="Final bill for reimbursement" />
              <div className="row">
                <button className="ghost" onClick={() => setRbill(DEMO_BILL)}>Use a synthetic final bill</button>
                <button className="primary" disabled={busy || !f.policy_id || rbill.trim().length < 10} onClick={() => act(() => call<Claim>("/tpa/reimbursements", {
                  patient: f.patient, hospital: f.hospital, policy_id: f.policy_id, diagnosis: f.diagnosis, bill_text: rbill, room_days: Number(f.planned_days) || null, admission_date: admission || null }))}>Submit reimbursement claim</button>
              </div>
            </>
          )}
          <h2 style={{ margin: "8px 0 0" }}>Claims</h2>
          <table className="t">
            <thead><tr><th>Claim</th><th>Patient</th><th>State</th><th>Time limit</th><th style={{ textAlign: "right" }}>Approved</th></tr></thead>
            <tbody>{list.map((c) => (
              <tr key={c.id} className={`click ${sel?.id === c.id ? "sel" : ""}`} onClick={() => open(c.id)}>
                <td className="mono small">{c.id}{c.route === "reimbursement" && <div className="muted">reimbursement</div>}</td><td>{c.patient}</td>
                <td style={{ color: STATE[c.state]?.[1] }}>{STATE[c.state]?.[0] ?? c.state}</td>
                <td className="small"><ClockTag c={c.clock} now={now} />{c.waiting_period_blocking && <div style={{ color: "#b42318" }}>waiting period not served</div>}</td>
                <td style={{ textAlign: "right" }}>{money(c.approved_total)}</td>
              </tr>))}
              {!list.length && <tr><td colSpan={5} className="muted">No claims yet. Request a pre-authorisation to start.</td></tr>}
            </tbody>
          </table>
        </section>

        {sel && (
          <section className="card grid" aria-live="polite">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h2 style={{ margin: 0 }}>{sel.patient}</h2>
              <span style={{ color: STATE[sel.state]?.[1], fontWeight: 600 }}>{STATE[sel.state]?.[0] ?? sel.state}</span>
            </div>
            <div className="row" style={{ gap: 22 }}>
              <div><div className="muted small">Estimate</div><strong>{money(sel.estimate)}</strong></div>
              <div><div className="muted small">Approved</div><strong>{money(sel.approved_total)}</strong></div>
              <div><div className="muted small">Sum insured left</div><strong>{money(sel.sum_insured_left)}</strong></div>
              {sel.proposed_settlement != null && <div><div className="muted small">Proposed settlement</div><strong style={{ fontSize: 20 }}>{money(sel.proposed_settlement)}</strong></div>}
              {sel.settled_amount != null && <div><div className="muted small">Settled</div><strong style={{ fontSize: 20 }}>{money(sel.settled_amount)}</strong></div>}
            </div>
            <div className="small"><ClockTag c={sel.clock} now={now} /></div>
            {!!sel.eligibility?.findings.length && (
              <div className={sel.eligibility.blocking ? "err" : "card"} role="status" style={{ padding: 10 }}>
                <strong>Waiting periods.</strong> {sel.eligibility.advice}
                <ul className="small" style={{ margin: "4px 0 0" }}>{sel.eligibility.findings.map((x) => <li key={x.rule}>{x.detail} <span className="muted">({x.clause})</span></li>)}</ul>
              </div>
            )}
            {[...(sel.notes ?? []), ...(sel.discharge_notes ?? []), ...(sel.final_bill?.checks.findings ?? [])].map((n, k) => <div key={k} className="err" role="status">{n}</div>)}
            {!!sel.final_bill?.risk.length && (
              <ul className="small" style={{ margin: 0 }}>{sel.final_bill.risk.map((r) => <li key={r.code}><strong>Worth a second look:</strong> {r.what} <span className="muted">Rule out first: {r.rule_out_first}.</span></li>)}</ul>
            )}

            {sel.route === "reimbursement" && sel.state === "query" && (
              <div className="grid">
                <textarea rows={5} value={bill} onChange={(e) => setBill(e.target.value)} placeholder="Paste the corrected or complete bill from the patient" aria-label="Bill sent again" />
                <div className="row">
                  <button className="ghost" onClick={() => setBill(DEMO_BILL)}>Use a synthetic final bill</button>
                  <button className="primary" disabled={busy || bill.trim().length < 10} onClick={() => go("discharge", { bill_text: bill })}>Send the bill again</button>
                </div>
              </div>
            )}
            {sel.route !== "reimbursement" && ["requested", "enhancement_requested", "query"].includes(sel.state) && (
              <div className="grid">
                <div className="row">
                  <input inputMode="decimal" placeholder={`Amount, up to ${money(Math.min(sel.estimate, sel.sum_insured_left ?? sel.estimate))}`} value={amt} onChange={(e) => setAmt(e.target.value)} />
                  <button className="primary" disabled={busy || !amt} onClick={() => go("approve", { amount: Number(amt), note: words })}>Approve</button>
                </div>
                <div className="row">
                  <input placeholder={sel.eligibility?.blocking ? "Reason to approve despite the waiting period, a question, or a reason to deny" : "Question for the hospital, or reason to deny"} value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                  <input placeholder="Policy clause (for a denial)" value={clause} onChange={(e) => setClause(e.target.value)} />
                </div>
                <div className="row">
                  {sel.state !== "query" && <button disabled={busy || !words} onClick={() => go("query", { text: words })}>Send query</button>}
                  <button disabled={busy || !words || !clause} onClick={() => go("deny", { text: words, clause })}>Deny</button>
                </div>
              </div>
            )}
            {sel.state === "approved" && (
              <div className="grid">
                <div className="row">
                  <input inputMode="decimal" placeholder="New estimate" value={amt} onChange={(e) => setAmt(e.target.value)} />
                  <input placeholder="Why more is needed" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                  <button disabled={busy || !amt || !words} onClick={() => go("enhance", { estimate: Number(amt), reason: words })}>Request enhancement</button>
                </div>
                <textarea rows={5} value={bill} onChange={(e) => setBill(e.target.value)} placeholder="Paste the final hospital bill at discharge" aria-label="Final bill" />
                <div className="row">
                  <button className="ghost" onClick={() => setBill(DEMO_BILL)}>Use a synthetic final bill</button>
                  <button className="primary" disabled={busy || bill.trim().length < 10} onClick={() => go("discharge", { bill_text: bill })}>Submit final bill</button>
                </div>
              </div>
            )}
            {sel.state === "discharged" && (
              <div className="grid">
                <div className="row">
                  <input inputMode="decimal" placeholder={money(sel.proposed_settlement)} value={amt} onChange={(e) => setAmt(e.target.value)} />
                  <input placeholder="Note (needed if you change the amount)" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                </div>
                <div className="row">
                  <button className="primary" disabled={busy} onClick={() => go("settle", { amount: amt ? Number(amt) : sel.proposed_settlement, note: words })}>Settle</button>
                  <button disabled={busy || !words} onClick={() => go("query", { text: words })}>Send query</button>
                </div>
              </div>
            )}

            {sel.documents && (
              <div className="grid" style={{ gap: 6 }}>
                <h3 style={{ margin: "6px 0 0" }}>Claim file {sel.documents.complete ? <span style={{ color: "#1f7a4d", fontSize: 14 }}>complete</span> : <span style={{ color: "#a86200", fontSize: 14 }}>{sel.documents.missing.length} missing</span>}</h3>
                <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                  {sel.documents.items.map((d) => (
                    <li key={d.doc} style={{ marginBottom: 3 }}>
                      <span style={{ color: d.received ? "#1f7a4d" : "#a86200", fontWeight: 600 }}>{d.received ? "Received" : "Missing"}</span> {d.label}
                      {!d.received && !["settled", "denied"].includes(sel.state) && (
                        <button className="ghost" style={{ marginLeft: 8, padding: "1px 8px" }} disabled={busy}
                          onClick={() => go("documents", { doc: d.doc, name: `${d.label} (received)` })}>Mark received</button>)}
                    </li>))}
                </ul>
                {!sel.documents.complete && !["settled", "denied"].includes(sel.state) && (
                  <div className="row"><button disabled={busy} onClick={() => go("request-documents", {})}>Send missing-document letter</button>
                    {sel.documents_requested && <span className="muted small">Last asked; reminder on {sel.documents_requested.remind_on}</span>}</div>)}
                {sel.letter && <pre className="small" style={{ whiteSpace: "pre-wrap", background: "#f6f7f4", padding: 10, borderRadius: 6, margin: 0 }}>{sel.letter.text}</pre>}
              </div>
            )}

            <h3 style={{ margin: "6px 0 0" }}>History</h3>
            <table className="t small">
              <tbody>{(sel.events ?? []).map((e, k) => (
                <tr key={k}><td style={{ whiteSpace: "nowrap" }}>{new Date(e.at * 1000).toLocaleString()}</td><td>{EVENT[e.kind] ?? e.kind}</td>
                  <td className="muted">{e.actor}</td>
                  <td className="muted">{["approved_total", "estimate", "amount", "proposed_settlement"].filter((k2) => typeof e[k2] === "number").map((k2) => money(e[k2] as number)).join(" · ")}{e.note ? ` · ${e.note}` : ""}{e.reason ? ` · ${e.reason}` : ""}{e.question ? ` · ${e.question}` : ""}{typeof e.name === "string" ? ` · ${e.name}` : ""}</td></tr>))}
              </tbody>
            </table>
          </section>
        )}
      </div>
    </div>
  );
}
