"use client";

// Cashless claims (India): pre-authorisation, enhancement, final bill at discharge, settlement.
// The server prepares every figure; a person approves and settles, and never the person who raised the request.
import { useCallback, useEffect, useState } from "react";

type Ev = { at: number; kind: string; actor: string | null; [k: string]: unknown };
// The desk's approval ladder (ml/codingict/tpa/claims.py): a claim waits for a processor (1) unless it was passed up
// to a team lead (2) or a doctor (3). Each level approves and settles up to its own limit.
type DeskHop = { action: "up" | "back"; from: number; to: number; by: string; note: string; at: number };
const DESK_LEVEL: Record<number, string> = { 1: "processor", 2: "team lead", 3: "doctor" };
type Claim = {
  level?: number; passed?: DeskHop[];
  assigned_to?: string | null; waiting_hours?: number; net_paid?: number | null;
  payment?: { utr: string; paid_on: string; gross: number; tds_pct: number; tds: number; net: number; payee: string; reconciled: boolean; reconciled_by?: string };
  advice?: string;
  id: string; state: string; route?: "cashless" | "reimbursement"; patient: string; hospital: string; policy_id: string; diagnosis?: string; estimate: number;
  approved_total: number; sum_insured_left?: number; proposed_settlement?: number; settled_amount?: number; patient_share?: number;
  notes?: string[]; discharge_notes?: string[]; policy_estimate?: { payable: number; billed: number };
  final_bill?: { checks: { findings: string[] }; risk: { code: string; what: string; rule_out_first: string }[] };
  documents?: { route: string; complete: boolean; missing: string[]; items: { doc: string; label: string; received: boolean; file: string | null }[] };
  documents_requested?: { missing: string[]; remind_on: string };
  letter?: { text: string; remind_on: string };
  events?: Ev[]; clock?: Clock | null; clocks?: Clock[]; waiting_period_blocking?: boolean;
  eligibility?: { findings: { rule: string; clause: string; status: string; detail: string }[]; blocking: boolean; advice: string;
    coverage?: { findings: { rule: string; status: string; detail: string }[]; blocking: boolean; advice: string } };
  payment_history?: { failed_reason?: string }[];
  hospital_email?: string | null; patient_email?: string | null;
  investigation_suggested?: boolean; investigation_suggested_reasons?: string[];
  investigation?: { status: string; reasons: string[]; assigned_to: string | null; findings: { text: string; by: string }[]; outcome: string | null; conclusion?: string } | null;
  approvals?: { kind: string; requested: number; approved: number; previous: number; delta: number; by: string; at: number; note?: string; reason?: string | null }[];
  appeal?: { grounds: string; late: boolean; outcome?: string; note?: string };
  grievances?: { text: string; channel: string; at: number }[];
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
  discharged: ["Final bill in, to settle", "#3b5bdb"], query: ["Query to hospital", "#a86200"], settled: ["Settled, to pay", "#3b5bdb"], paid: ["Paid", "#1f7a4d"], payment_instructed: ["Payment sent to bank", "#3b5bdb"], payment_failed: ["Payment failed", "#b42318"], appeal: ["Appeal open", "#a86200"], denied_final: ["Denied after appeal", "#b42318"], denied: ["Denied", "#b42318"],
};
const EVENT: Record<string, string> = {
  PreauthRequested: "Pre-auth requested", PreauthApproved: "Pre-auth approved", EnhancementRequested: "Enhancement requested",
  EnhancementApproved: "Enhancement approved", FinalBillSubmitted: "Final bill submitted", DocumentReceived: "Document received", DocumentsRequested: "Missing documents requested", PassedUp: "Passed up a level", SentBack: "Sent back a level", Assigned: "Assigned", Unassigned: "Unassigned", Paid: "Paid", PaymentInstructed: "Payment instruction sent", PaymentConfirmed: "Payment confirmed by bank", PaymentFailed: "Payment failed", AppealRaised: "Appeal raised", AppealDecided: "Appeal decided", GrievanceRecorded: "Grievance recorded", LetterSent: "Letter emailed", LetterQueued: "Letter queued", MessageSent: "Message sent", MessageRetry: "Message will be retried", MessageFailed: "Message failed", MessageOutcomeUnknown: "Message outcome unknown", MessageResolved: "Message resolved by a person", ReferredForInvestigation: "Referred for investigation", InvestigationUpdated: "Investigation updated", InvestigationClosed: "Investigation closed", ContactsUpdated: "Contact emails updated", Reconciled: "Matched in bank statement", ReimbursementSubmitted: "Reimbursement claim submitted", Settled: "Settled", QueryRaised: "Query raised", Denied: "Denied",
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
  const [desk, setDesk] = useState<{ limits: Record<string, number | null>; tds_pct: number; your_role: string | null; your_limit: number | null; your_level?: number | null; waiting_by_level?: Record<string, number>; ladder?: { level: number; name: string; role: string; limit: number | null }[]; note: string } | null>(null);
  const [why, setWhy] = useState("");                        // the reason for passing a claim up, or the note for sending it back
  const [alerts, setAlerts] = useState<{ configured: boolean; alerts: { key: string; subject: string; urgent: boolean }[] } | null>(null);
  const [alertNote, setAlertNote] = useState<string | null>(null);
  const [pay, setPay] = useState({ utr: "", paid_on: new Date().toISOString().slice(0, 10), tds: "" });
  const [assignTo, setAssignTo] = useState("");
  const [mails, setMails] = useState({ hospital: "", patient: "" });
  const [sendTo, setSendTo] = useState<"hospital" | "patient">("hospital");
  const [m, setM] = useState<Record<string, unknown> | null>(null);
  const [box, setBox] = useState<{ id: string; claim: string; kind: string; status: string; attempts: number; last_error: string | null; to?: string; subject?: string }[]>([]);
  const [stmt, setStmt] = useState("");
  const [recon, setRecon] = useState<{ matched: { claim: string; payee: string; amount: number; how: string }[]; statement_rows_unmatched: Record<string, string>[]; payments_not_in_statement: { claim: string; payee: string; amount: number; utr: string }[] } | null>(null);
  const [reminders, setReminders] = useState<{ id: string; patient: string; missing: string[] }[]>([]);
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => { const t = setInterval(() => setNow(Date.now() / 1000), 30_000); return () => clearInterval(t); }, []);

  const load = useCallback(async () => {
    setList(await call<Claim[]>("/tpa/claims").catch(() => []));
    setTimes(await call<Timeliness>("/tpa/timeliness").catch(() => null));
    setDesk(await call<typeof desk>("/tpa/settings").catch(() => null));
    setM(await call<Record<string, unknown>>("/tpa/metrics").catch(() => null));
    setBox(await call<typeof box>("/tpa/outbox").catch(() => []));
    setAlerts(await call<typeof alerts>("/tpa/alerts").catch(() => null));
    setReminders(await call<{ id: string; patient: string; missing: string[] }[]>("/tpa/reminders").catch(() => []));
  }, []);
  useEffect(() => {
    load();
    call<Policy[]>("/policies").then((p) => { setPolicies(p); if (p[0]) setF((x) => ({ ...x, policy_id: x.policy_id || p[0].id })); }).catch(() => {});
  }, [load]);

  async function act(fn: () => Promise<Claim>) {
    setBusy(true); setErr(null);
    try { const c = await fn(); setSel(c); setAmt(""); setWords(""); setClause(""); setWhy(""); await load(); }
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
        {desk?.ladder && (
          <p className="small" style={{ margin: "4px 0 0" }}>
            <span className="muted">Who may approve and settle: </span>
            {desk.ladder.map((l, n) => <span key={l.level}>{n > 0 && " · "}a {l.name} {l.limit == null ? "any amount" : `up to ₹${money(l.limit)}`}</span>)}.
            {desk.your_level != null && <> <strong>{desk.your_level > 0 ? `You are at level ${desk.your_level} (${DESK_LEVEL[desk.your_level]}).` : "Your role does not approve on this desk."}</strong></>}
            <span className="muted"> A claim above your limit is passed up, one level at a time.</span>
            {desk.waiting_by_level && <> Open claims waiting: {[1, 2, 3].map((n) => `${desk.waiting_by_level?.[n] ?? 0} with a ${DESK_LEVEL[n]}`).join(" · ")}.</>}
          </p>
        )}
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
      {m && (m.claims as number) > 0 && (() => {
        const t = (x: unknown, suf = "") => (x == null ? "-" : `${x}${suf}`);
        const pd = m.preauth_decision_minutes as { n: number; median: number | null; p90: number | null };
        const bs = m.bill_to_settlement_hours as { n: number; median: number | null };
        return (
          <section className="card" aria-label="Desk measures">
            <div className="row" style={{ gap: 26, alignItems: "flex-start" }}>
              <div><div className="muted small">Pre-auth decision, median / 90th pct</div><strong>{t(pd.median, " min")} / {t(pd.p90, " min")}</strong> <span className="muted small">n={pd.n}</span></div>
              <div><div className="muted small">Final bill to settlement, median</div><strong>{t(bs.median, " h")}</strong> <span className="muted small">n={bs.n}</span></div>
              <div><div className="muted small">Query rate</div><strong>{t(m.query_rate_pct, "%")}</strong></div>
              <div><div className="muted small">Enhancement rate</div><strong>{t(m.enhancement_rate_pct, "%")}</strong></div>
              <div><div className="muted small">Denial rate</div><strong>{t(m.denial_rate_pct, "%")}</strong></div>
              <div><div className="muted small">Appeals overturned</div><strong>{t(m.appeal_overturn_pct, "%")}</strong> <span className="muted small">of {String(m.appeals)}</span></div>
              <div><div className="muted small">Payments failed</div><strong>{t(m.payment_failure_pct, "%")}</strong> <span className="muted small">of {String(m.payments)}</span></div>
              <div><div className="muted small">Paid and matched in bank</div><strong>{t(m.reconciled_pct, "%")}</strong> <span className="muted small">of {String(m.paid)}</span></div>
            </div>
            <p className="muted small" style={{ margin: "8px 0 0" }}>{String(m.claims)} claims ({String(m.cashless)} cashless, {String(m.reimbursement)} reimbursement). Measures of this desk's own claims, synthetic ones included; not market benchmarks.</p>
          </section>
        );
      })()}
      <div className="grid g2" style={{ alignItems: "start" }}>
        <section className="card grid" style={{ gap: 6 }}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>Email alerts</h2>
            <button disabled={busy || !alerts?.alerts.length} onClick={async () => {
              const r = await call<{ configured: boolean; sent: number; new: number; note?: string }>("/tpa/alerts/send", {}).catch((e) => ({ configured: false, sent: 0, new: 0, note: (e as Error).message }));
              setAlertNote(r.configured ? `Sent ${r.sent} new alert${r.sent === 1 ? "" : "s"}.` : r.note ?? "Email is not configured."); load();
            }}>Send alerts now</button>
          </div>
          <p className="muted small" style={{ margin: 0 }}>{alerts?.configured ? "Email is set up. Each alert goes once, to the person the claim is with, or to the desk list." : "Email is not set up yet (SMTP settings on the server). Alerts are listed here meanwhile."} Your approval limit: {desk ? (desk.your_limit == null ? "no limit" : money(desk.your_limit)) : "-"}.</p>
          {alertNote && <div className="small" role="status">{alertNote}</div>}
          <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
            {(alerts?.alerts ?? []).map((x) => <li key={x.key} style={{ color: x.urgent ? "#b42318" : undefined }}>{x.subject}</li>)}
            {!alerts?.alerts.length && <li className="muted">Nothing due.</li>}
          </ul>
        </section>
        <section className="card grid" style={{ gap: 6 }}>
          <h2 style={{ margin: 0 }}>Bank reconciliation</h2>
          <textarea rows={3} value={stmt} onChange={(e) => setStmt(e.target.value)} placeholder={"Paste the bank statement as CSV: date, narration or UTR, amount"} aria-label="Bank statement CSV" />
          <div className="row"><button disabled={busy || stmt.trim().length < 5} onClick={async () => {
            setBusy(true); setErr(null);
            try { setRecon(await call("/tpa/reconcile", { csv: stmt })); await load(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
          }}>Match payments</button></div>
          {recon && (
            <div className="small">
              <div><strong>{recon.matched.length}</strong> matched{recon.matched.length ? `: ${recon.matched.map((m) => `${m.payee} ${money(m.amount)} (by ${m.how})`).join("; ")}` : ""}</div>
              <div style={{ color: recon.statement_rows_unmatched.length ? "#a86200" : undefined }}><strong>{recon.statement_rows_unmatched.length}</strong> statement line(s) with no payment{recon.statement_rows_unmatched.map((r, i) => <div key={i} className="muted">{r.date} {r.amount} {r.ref}{r.why ? `: ${r.why}` : ""}</div>)}</div>
              <div style={{ color: recon.payments_not_in_statement.length ? "#a86200" : undefined }}><strong>{recon.payments_not_in_statement.length}</strong> payment(s) not in this statement{recon.payments_not_in_statement.length ? `: ${recon.payments_not_in_statement.map((p) => `${p.payee} ${money(p.amount)} UTR ${p.utr}`).join("; ")}` : ""}</div>
            </div>
          )}
        </section>
      </div>
      {box.some((x) => x.status !== "sent" && x.status !== "cancelled") && (
        <section className="card grid" style={{ gap: 6 }}>
          <h2 style={{ margin: 0 }}>Outgoing messages waiting</h2>
          <p className="muted small" style={{ margin: 0 }}>Letters and payment instructions are saved with the claim first, then sent. "Unknown" means the other side did not answer: check with them before resending.</p>
          <table className="t small">
            <thead><tr><th>Claim</th><th>What</th><th>Status</th><th>Tries</th><th>Last error</th><th></th></tr></thead>
            <tbody>{box.filter((x) => x.status !== "sent" && x.status !== "cancelled").map((x) => (
              <tr key={x.id}><td className="mono">{x.claim}</td><td>{x.kind === "email" ? `Email to ${x.to}: ${x.subject}` : "Payment instruction (no finance connector yet)"}</td>
                <td style={{ color: x.status === "queued" ? undefined : "#b42318" }}>{x.status}</td><td>{x.attempts}</td><td className="muted">{x.last_error ?? ""}</td>
                <td>{["unknown", "failed"].includes(x.status) && <>
                  <button className="ghost" style={{ padding: "1px 6px" }} disabled={busy} onClick={async () => { const note = window.prompt("What did you check with the other side?"); if (note) { await call(`/tpa/outbox/${encodeURIComponent(x.id)}/resolve`, { outcome: "sent", note }).catch((e) => setErr((e as Error).message)); load(); } }}>It arrived</button>
                  <button className="ghost" style={{ padding: "1px 6px" }} disabled={busy} onClick={async () => { const note = window.prompt("Why send it again?"); if (note) { await call(`/tpa/outbox/${encodeURIComponent(x.id)}/resolve`, { outcome: "requeue", note }).catch((e) => setErr((e as Error).message)); load(); } }}>Send again</button>
                </>}</td></tr>))}
            </tbody>
          </table>
        </section>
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
            <thead><tr><th>Claim</th><th>Patient</th><th>State</th><th>Time limit</th><th>With</th><th style={{ textAlign: "right" }}>Approved</th></tr></thead>
            <tbody>{list.map((c) => (
              <tr key={c.id} className={`click ${sel?.id === c.id ? "sel" : ""}`} onClick={() => open(c.id)}>
                <td className="mono small">{c.id}{c.route === "reimbursement" && <div className="muted">reimbursement</div>}</td><td>{c.patient}</td>
                <td style={{ color: STATE[c.state]?.[1] }}>{STATE[c.state]?.[0] ?? c.state}</td>
                <td className="small"><ClockTag c={c.clock} now={now} />{c.waiting_period_blocking && <div style={{ color: "#b42318" }}>waiting period not served</div>}</td>
                <td className="small">{(c.level ?? 1) > 1 && !["paid", "denied"].includes(c.state) && <div style={{ color: "#b54708" }}>waiting for a {DESK_LEVEL[c.level ?? 1]}</div>}{c.assigned_to ?? <span className="muted">unassigned</span>}{c.waiting_hours != null && !["paid", "denied"].includes(c.state) && <div className="muted">waiting {c.waiting_hours < 24 ? `${c.waiting_hours} h` : `${Math.floor(c.waiting_hours / 24)} d`}</div>}</td>
                <td style={{ textAlign: "right" }}>{money(c.approved_total)}</td>
              </tr>))}
              {!list.length && <tr><td colSpan={6} className="muted">No claims yet. Request a pre-authorisation to start.</td></tr>}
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
            {!!(sel.eligibility?.findings.length || sel.eligibility?.coverage) && (
              <div className={sel.eligibility.blocking ? "err" : "card"} role="status" style={{ padding: 10 }}>
                <strong>Eligibility.</strong> {sel.eligibility.advice}
                <ul className="small" style={{ margin: "4px 0 0" }}>
                  {(sel.eligibility.coverage?.findings ?? []).map((x) => <li key={"c" + x.rule} style={{ color: x.status === "fails" ? "#b42318" : undefined }}>{x.status === "not_checked" ? "Not checked: " : ""}{x.detail}</li>)}
                  {sel.eligibility.findings.map((x) => <li key={x.rule}>{x.detail} <span className="muted">({x.clause})</span></li>)}
                </ul>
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
            {["requested", "approved", "enhancement_requested", "discharged", "query"].includes(sel.state) && (
              <div className="grid small" style={{ gap: 4 }}>
                <div>
                  <span className="muted">Waiting for: </span><strong>a {DESK_LEVEL[sel.level ?? 1]} (level {sel.level ?? 1} of 3)</strong>
                  {(sel.passed ?? []).map((h, i) => (
                    <div key={i} className="muted">{h.by} {h.action === "up" ? `passed it up to a ${DESK_LEVEL[h.to]}` : `sent it back to a ${DESK_LEVEL[h.to]}`} on {new Date(h.at * 1000).toLocaleString()}: “{h.note}”</div>
                  ))}
                </div>
                <div className="row" style={{ gap: 8 }}>
                  <input placeholder="Why it goes up, or the note when it goes back" value={why} onChange={(e) => setWhy(e.target.value)} style={{ flex: 1 }} aria-label="Reason for passing the claim up or sending it back" />
                  {(sel.level ?? 1) < 3 && <button className="ghost" disabled={busy || why.trim().length < 3} onClick={() => go("pass-up", { note: why })}>Pass up to a {DESK_LEVEL[(sel.level ?? 1) + 1]}</button>}
                  {(sel.level ?? 1) > 1 && <button className="ghost" disabled={busy || why.trim().length < 3} onClick={() => go("send-back", { note: why })}>Send back to a {DESK_LEVEL[(sel.level ?? 1) - 1]}</button>}
                </div>
              </div>
            )}
            {!["paid", "denied"].includes(sel.state) && (
              <div className="row small" style={{ gap: 8 }}>
                <span className="muted">With: <strong>{sel.assigned_to ?? "nobody"}</strong></span>
                <button className="ghost" style={{ padding: "1px 8px" }} disabled={busy} onClick={() => go("assign", { to: "me" })}>Take it</button>
                <input placeholder="or assign to (email)" value={assignTo} onChange={(e) => setAssignTo(e.target.value)} style={{ maxWidth: 200 }} />
                <button className="ghost" style={{ padding: "1px 8px" }} disabled={busy || !assignTo.includes("@")} onClick={() => go("assign", { to: assignTo })}>Assign</button>
              </div>
            )}
            {["settled", "payment_failed"].includes(sel.state) && (
              <div className="grid">
                <h3 style={{ margin: "4px 0 0" }}>Payment to {sel.route === "reimbursement" ? "the patient" : "the hospital"}</h3>
                {sel.state === "payment_failed" && <div className="err" role="status">The last payment failed: {sel.payment_history?.[sel.payment_history.length - 1]?.failed_reason}. Send a new instruction once the cause is fixed.</div>}
                <div className="row">
                  <input inputMode="decimal" style={{ maxWidth: 110 }} placeholder={`TDS ${desk?.tds_pct ?? 10}%`} value={pay.tds} onChange={(e) => setPay({ ...pay, tds: e.target.value })} aria-label="TDS percent" />
                  <button className="primary" disabled={busy} onClick={() => go("instruct-payment", { tds_pct: pay.tds === "" ? null : Number(pay.tds) })}>Send payment instruction</button>
                </div>
                <p className="muted small" style={{ margin: 0 }}>Step 1 of 2. Nothing is paid until the bank confirms. The person who settled the claim cannot release its payment; the TDS rate is your finance team's setting.</p>
              </div>
            )}
            {sel.state === "payment_instructed" && sel.payment && (
              <div className="grid">
                <h3 style={{ margin: "4px 0 0" }}>Waiting for the bank: {money(sel.payment.net)} to {sel.payment.payee}</h3>
                <div className="row">
                  <input placeholder="Bank reference (UTR)" value={pay.utr} onChange={(e) => setPay({ ...pay, utr: e.target.value })} />
                  <input type="date" value={pay.paid_on} onChange={(e) => setPay({ ...pay, paid_on: e.target.value })} />
                  <button className="primary" disabled={busy || pay.utr.length < 6} onClick={() => go("confirm-payment", { utr: pay.utr, paid_on: pay.paid_on })}>Confirm payment</button>
                </div>
                <div className="row">
                  <input placeholder="Why it failed (returned, wrong account…)" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                  <button disabled={busy || !words} onClick={() => go("fail-payment", { text: words })}>Mark failed</button>
                </div>
                <p className="muted small" style={{ margin: 0 }}>Step 2 of 2. Or paste the bank statement under Bank reconciliation: a matching line confirms it.</p>
              </div>
            )}
            {sel.state === "denied" && (
              <div className="grid">
                <div className="row">
                  <button disabled={busy} onClick={async () => { try { const l = await call<{ text: string }>(`/tpa/claims/${sel.id}/denial-letter`); setSel({ ...sel, letter: { text: l.text, remind_on: "" } }); } catch (e) { setErr((e as Error).message); } }}>Show denial letter</button>
                </div>
                <div className="row">
                  <input placeholder="Grounds for appeal from the hospital or patient" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                  <button disabled={busy || !words} onClick={() => go("appeal", { text: words })}>Record appeal</button>
                </div>
              </div>
            )}
            {sel.state === "appeal" && sel.appeal && (
              <div className="grid">
                <div className="small"><strong>Appeal{sel.appeal.late ? " (raised after the deadline)" : ""}:</strong> {sel.appeal.grounds}</div>
                <div className="row">
                  <input placeholder="Reason for the decision" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                  <button className="primary" disabled={busy || !words} onClick={() => go("appeal-decision", { outcome: "overturned", note: words })}>Overturn: reopen the claim</button>
                  <button disabled={busy || !words} onClick={() => go("appeal-decision", { outcome: "upheld", note: words })}>Uphold the denial</button>
                </div>
                <p className="muted small" style={{ margin: 0 }}>The person who denied the claim cannot decide its appeal.</p>
              </div>
            )}
            {sel.state === "denied_final" && (
              <div className="grid">
                <div className="small">Denial upheld on appeal{sel.appeal?.note ? `: ${sel.appeal.note}` : ""}. Further complaints go to the insurer's grievance officer, then the Insurance Ombudsman.</div>
                <div className="row">
                  <input placeholder="Record a grievance (what, and through which channel)" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                  <button disabled={busy || !words} onClick={() => go("grievance", { text: words })}>Record grievance</button>
                </div>
                {(sel.grievances ?? []).map((g, i) => <div key={i} className="muted small">{new Date(g.at * 1000).toLocaleDateString()}: {g.text} ({g.channel})</div>)}
              </div>
            )}
            {sel.payment && sel.payment.utr && (
              <div className="small">
                Paid {money(sel.payment.net)} to {sel.payment.payee} on {sel.payment.paid_on} (UTR {sel.payment.utr}; TDS {money(sel.payment.tds)}).{" "}
                <span style={{ color: sel.payment.reconciled ? "#1f7a4d" : "#a86200", fontWeight: 600 }}>{sel.payment.reconciled ? `Matched in the bank statement (by ${sel.payment.reconciled_by})` : "Not yet matched in a bank statement"}</span>
              </div>
            )}
            {sel.advice && <pre className="small" style={{ whiteSpace: "pre-wrap", background: "#f6f7f4", padding: 10, borderRadius: 6, margin: 0 }}>{sel.advice}</pre>}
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
                <div className="row" style={{ gap: 8 }}>
                  <button className="ghost" disabled={busy} title="FHIR R4 ClaimBundle per the NRCeS ABDM guide. Built and checked here; not sent, NHCX is not connected."
                    onClick={async () => {
                      try {
                        const j = await call<{ bundle: unknown; problems: string[]; ready: boolean }>(`/tpa/claims/${sel.id}/nhcx`);
                        const url = URL.createObjectURL(new Blob([JSON.stringify(j.bundle, null, 2)], { type: "application/fhir+json" }));
                        const a = document.createElement("a"); a.href = url; a.download = `${sel.id}-nhcx-bundle.json`; a.click(); URL.revokeObjectURL(url);
                        if (j.problems.length) setErr(`NHCX bundle ${j.ready ? "downloaded with warnings" : "downloaded, not ready"}: ${j.problems.join("; ")}`);
                      } catch (e) { setErr((e as Error).message); }
                    }}>Download NHCX bundle (not sent)</button>
                </div>
                {sel.letter && <pre className="small" style={{ whiteSpace: "pre-wrap", background: "#f6f7f4", padding: 10, borderRadius: 6, margin: 0 }}>{sel.letter.text}</pre>}
              </div>
            )}

            {!!(sel.investigation || sel.investigation_suggested || sel.final_bill?.risk.length) && !["paid", "denied_final"].includes(sel.state) && (
              <div className={sel.investigation && sel.investigation.status !== "closed" ? "err" : "card"} style={{ padding: 10 }}>
                <strong>Investigation.</strong>{" "}
                {!sel.investigation && <>
                  {sel.investigation_suggested ? "Two or more risk indicators on this bill: consider a referral." : "Refer only if something needs checking; risk indicators are prompts, not findings."}
                  <div className="row" style={{ marginTop: 6 }}><button disabled={busy} onClick={() => go("refer", { reasons: sel.investigation_suggested_reasons?.length ? sel.investigation_suggested_reasons : (sel.final_bill?.risk ?? []).map((r) => r.what).concat(words ? [words] : []).slice(0, 20), note: words })}>Refer for investigation</button></div>
                </>}
                {sel.investigation && <>
                  {sel.investigation.status === "closed" ? `Closed: ${sel.investigation.outcome}. ${sel.investigation.conclusion ?? ""}` : `Open (${sel.investigation.status.replace("_", " ")}${sel.investigation.assigned_to ? `, with ${sel.investigation.assigned_to}` : ""}). Settlement waits until it is closed.`}
                  <ul className="small" style={{ margin: "4px 0" }}>{sel.investigation.reasons.map((r, i) => <li key={i}>{r}</li>)}{sel.investigation.findings.map((f, i) => <li key={"f" + i}><em>Finding:</em> {f.text} <span className="muted">({f.by})</span></li>)}</ul>
                  {sel.investigation.status !== "closed" && (
                    <div className="row small">
                      <input placeholder="Finding, or the conclusion" value={words} onChange={(e) => setWords(e.target.value)} style={{ flex: 1 }} />
                      <button className="ghost" disabled={busy} onClick={() => go("investigation", { assign_to: "me", finding: words || null })}>{words ? "Add finding" : "Take it"}</button>
                      <button disabled={busy || !words} onClick={() => go("close-investigation", { outcome: "cleared", note: words })}>Close: cleared</button>
                      <button disabled={busy || !words} onClick={() => go("close-investigation", { outcome: "confirmed", note: words })}>Close: confirmed</button>
                      <button disabled={busy || !words} onClick={() => go("close-investigation", { outcome: "inconclusive", note: words })}>Close: inconclusive</button>
                    </div>
                  )}
                </>}
              </div>
            )}
            {!!sel.approvals?.length && (
              <div>
                <h3 style={{ margin: "6px 0 4px" }}>Approvals</h3>
                <table className="t small">
                  <thead><tr><th>Step</th><th style={{ textAlign: "right" }}>Asked</th><th style={{ textAlign: "right" }}>Approved</th><th style={{ textAlign: "right" }}>Change</th><th>By</th><th>Why</th></tr></thead>
                  <tbody>{sel.approvals.map((a, i) => (
                    <tr key={i}><td>{a.kind === "initial" ? "Pre-auth" : "Enhancement"}</td><td style={{ textAlign: "right" }}>{money(a.requested)}</td><td style={{ textAlign: "right" }}>{money(a.approved)}</td>
                      <td style={{ textAlign: "right" }}>{a.kind === "initial" ? "" : `+${money(a.delta)}`}</td><td className="muted">{a.by}</td><td className="muted">{[a.reason, a.note].filter(Boolean).join(" · ")}</td></tr>))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="grid" style={{ gap: 6 }}>
              <h3 style={{ margin: "6px 0 0" }}>Letters by email</h3>
              <div className="row small">
                <input placeholder={sel.hospital_email ?? "hospital email"} value={mails.hospital} onChange={(e) => setMails({ ...mails, hospital: e.target.value })} aria-label="Hospital email" />
                <input placeholder={sel.patient_email ?? "patient email"} value={mails.patient} onChange={(e) => setMails({ ...mails, patient: e.target.value })} aria-label="Patient email" />
                <button className="ghost" disabled={busy || (!mails.hospital && !mails.patient)} onClick={() => { go("contacts", { hospital_email: mails.hospital || null, patient_email: mails.patient || null }); setMails({ hospital: "", patient: "" }); }}>Save emails</button>
              </div>
              <div className="row small">
                <select value={sendTo} onChange={(e) => setSendTo(e.target.value as "hospital" | "patient")} aria-label="Send to"><option value="hospital">to the hospital</option><option value="patient">to the patient</option></select>
                {["denied", "denied_final", "appeal"].includes(sel.state) && <button disabled={busy} onClick={() => go("send-letter", { kind: "denial", to: sendTo })}>Email denial letter</button>}
                {sel.documents && !sel.documents.complete && !["paid", "denied", "denied_final"].includes(sel.state) && <button disabled={busy} onClick={() => go("send-letter", { kind: "missing_documents", to: sendTo })}>Email missing-document letter</button>}
                {["settled", "payment_instructed", "payment_failed", "paid"].includes(sel.state) && <button disabled={busy} onClick={() => go("send-letter", { kind: "settlement", to: sendTo })}>Email settlement letter</button>}
                {sel.state === "paid" && <button disabled={busy} onClick={() => go("send-letter", { kind: "payment_advice", to: sendTo })}>Email payment advice</button>}
              </div>
            </div>

            <h3 style={{ margin: "6px 0 0" }}>History</h3>
            <table className="t small">
              <tbody>{(sel.events ?? []).map((e, k) => (
                <tr key={k}><td style={{ whiteSpace: "nowrap" }}>{new Date(e.at * 1000).toLocaleString()}</td><td>{EVENT[e.kind] ?? e.kind}</td>
                  <td className="muted">{e.actor}</td>
                  <td className="muted">{["approved_total", "estimate", "amount", "proposed_settlement"].filter((k2) => typeof e[k2] === "number").map((k2) => money(e[k2] as number)).join(" · ")}{e.note ? ` · ${e.note}` : ""}{e.reason ? ` · ${e.reason}` : ""}{e.question ? ` · ${e.question}` : ""}{typeof e.name === "string" ? ` · ${e.name}` : ""}{typeof e.to === "string" ? ` · to ${e.to}` : ""}{typeof e.utr === "string" ? ` · UTR ${e.utr}` : ""}{typeof e.letter === "string" ? ` · ${String(e.letter).replace("_", " ")}` : ""}</td></tr>))}
              </tbody>
            </table>
          </section>
        )}
      </div>
    </div>
  );
}
