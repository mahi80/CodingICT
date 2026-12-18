"use client";

// India hospital bill -> itemised lines -> payable estimate from a policy schedule.
// Two steps: read the bill (paste text, or upload a PDF, scan or text file), then enter the policy values and see every
// step of the calculation. The server does the arithmetic; this page only shows it. The result is an estimate.
import { useRef, useState } from "react";
import { fileNameHeader } from "@/lib/limits";

type Item = { description: string; amount: number; category: string };
type Bill = {
  patient: string | null; policy_no: string | null; tpa_or_insurer: string | null; admission_date: string | null; discharge_date: string | null;
  items: Item[]; line_total: number; tax: number | null; bill_total: number | null; icd10_codes: string[];
  checks: { ok: boolean; findings: string[] };
  risk?: { code: string; level: "review" | "note"; what: string; why: string; rule_out_first: string }[];
};
type Line = { description: string; category: string; billed: number; allowed: number; reasons: string[] };
type Calc = {
  estimate: true; lines: Line[]; steps: { step: string; formula: string; clause: string }[]; warnings: string[]; disclaimer: string;
  totals: { billed: number; tax: number; allowed_before_copay: number; copay: number; payable: number; patient_share: number };
};

const DEMO_BILL = `SYNTHETIC DEMO DATA - not a real patient
Demo Hospital (fictional)
Patient Name: Demo Patient 1
Policy No: DEMO-42643   TPA: Medi Assist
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

const CATS = ["room", "surgery", "pharmacy", "investigation", "consultation", "consumables", "other"];
const money = (n: number) => n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

async function call<T>(path: string, init: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, { ...init, cache: "no-store" });
  if (!res.ok) {
    let d: unknown = res.statusText;
    try { d = (await res.json()).detail; } catch { /* not JSON */ }
    throw new Error(typeof d === "string" ? d : JSON.stringify(d));
  }
  return res.json() as Promise<T>;
}

export default function Billing() {
  const file = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const [bill, setBill] = useState<Bill | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [calc, setCalc] = useState<Calc | null>(null);
  const [p, setP] = useState({
    source: "", sum_insured: "", used: "0", copay: "0", cap: "", days: "", prop: false, propCats: ["surgery", "consultation", "investigation"],
    subLimits: "", nonPayable: "", tax: true,
  });

  async function readBill(t: string) {
    setErr(null); setCalc(null); setBusy(true);
    try { setBill(await call<Bill>("/intake/bill", { method: "POST", body: t })); }
    catch (e) { setErr((e as Error).message); setBill(null); }
    finally { setBusy(false); }
  }

  async function onFile(f: File) {
    setErr(null); setBusy(true);
    try {
      if (/\.(txt|text)$/i.test(f.name)) { const t = await f.text(); setText(t); await readBill(t); return; }
      const doc = await call<{ text: string }>("/intake/document",      // the name in a header, never in the address
        { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream", ...fileNameHeader(f.name) } });
      setText(doc.text); await readBill(doc.text);
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }

  function loadDemoPolicy() {
    setP({ source: "Demo Policy Schedule (fictional)", sum_insured: "300000", used: "0", copay: "10", cap: "3500", days: "", prop: true,
      propCats: ["surgery", "consultation", "investigation"], subLimits: "pharmacy=8000",
      nonPayable: "registration|admission kit | Demo schedule item 4: administrative charges", tax: true });
  }

  function policyJson() {
    const sub: Record<string, number> = {};
    for (const l of p.subLimits.split("\n").map((x) => x.trim()).filter(Boolean)) {
      const [k, v] = l.split("=").map((x) => x.trim());
      if (!k || !(Number(v) >= 0) || v === "") throw new Error(`Sub-limit "${l}" should look like pharmacy=8000`);
      sub[k] = Number(v);
    }
    const non = p.nonPayable.split("\n").map((x) => x.trim()).filter(Boolean).map((l) => {
      const [match, clause] = l.split("|").length > 2 ? [l.slice(0, l.lastIndexOf("|")), l.slice(l.lastIndexOf("|") + 1)] : l.split("|");
      return { match: match.trim(), clause: (clause || "policy non-payable list").trim() };
    });
    if (!(Number(p.sum_insured) > 0)) throw new Error("Enter the sum insured.");
    return {
      source: p.source || "unspecified", version: "entered-on-screen", sum_insured: Number(p.sum_insured), used_sum_insured: Number(p.used) || 0,
      copay_pct: Number(p.copay) || 0, room_rent_cap_per_day: p.cap === "" ? null : Number(p.cap), proportionate_deduction: p.prop,
      proportionate_categories: p.propCats, sub_limits: sub, non_payable: non, tax_payable: p.tax,
    };
  }

  async function run() {
    if (!bill) return;
    setErr(null); setBusy(true);
    try {
      const body = { bill, policy: policyJson(), room_days: p.days ? Number(p.days) : null };
      setCalc(await call<Calc>("/intake/policy-calc", { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }));
    } catch (e) { setErr((e as Error).message); setCalc(null); }
    finally { setBusy(false); }
  }

  const set = <K extends keyof typeof p>(k: K, v: (typeof p)[K]) => setP((x) => ({ ...x, [k]: v }));

  return (
    <div className="grid" style={{ maxWidth: 980 }}>
      <div>
        <h1>Bill and policy calculator</h1>
        <p className="muted">Read an itemised hospital bill, then work out what a policy would pay. The result is an estimate from the values you enter, not a claim decision.</p>
      </div>
      {err && <div className="err" role="alert">{err}</div>}

      <section className="card grid">
        <h2 style={{ margin: 0 }}>1. The bill</h2>
        <textarea rows={8} value={text} onChange={(e) => setText(e.target.value)} placeholder="Paste the text of the bill here, or upload a file." aria-label="Bill text" />
        <div className="row">
          <button className="primary" disabled={busy || text.trim().length < 20} onClick={() => readBill(text)}>Read the bill</button>
          <button disabled={busy} onClick={() => file.current?.click()}>Upload PDF, scan or text file</button>
          <button className="ghost" disabled={busy} onClick={() => { setText(DEMO_BILL); readBill(DEMO_BILL); }}>Try a synthetic bill</button>
          <input ref={file} type="file" hidden accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt,.docx"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ""; }} />
        </div>
        {bill && (
          <>
            <div className="row muted">
              {bill.patient && <span>Patient: {bill.patient}</span>}
              {bill.tpa_or_insurer && <span>· {bill.tpa_or_insurer}</span>}
              {bill.admission_date && <span>· Admitted {bill.admission_date}</span>}
              {bill.discharge_date && <span>· Discharged {bill.discharge_date}</span>}
              {bill.icd10_codes.length > 0 && <span>· {bill.icd10_codes.join(", ")}</span>}
            </div>
            <table className="t">
              <thead><tr><th>Item</th><th>Category</th><th style={{ textAlign: "right" }}>Amount</th></tr></thead>
              <tbody>
                {bill.items.map((i, k) => <tr key={k}><td>{i.description}</td><td>{i.category}</td><td style={{ textAlign: "right" }}>{money(i.amount)}</td></tr>)}
                <tr><td colSpan={2} className="muted">Lines {bill.tax ? `+ tax ${money(bill.tax)}` : ""} · stated total</td>
                  <td style={{ textAlign: "right" }}>{money(bill.line_total)}{bill.bill_total != null ? ` / ${money(bill.bill_total)}` : ""}</td></tr>
              </tbody>
            </table>
            {bill.checks.findings.map((f, k) => <div key={k} className="err" role="status">{f}</div>)}
            {!!bill.risk?.length && (
              <div className="card" style={{ borderColor: "#c98a12" }}>
                <strong>Worth a second look</strong>
                <p className="muted small" style={{ margin: "4px 0 8px" }}>Prompts for a reviewer, not findings of fraud. Rule out the usual explanation first.</p>
                <ul className="small" style={{ margin: 0 }}>
                  {bill.risk.map((r) => (
                    <li key={r.code}><strong>{r.what}</strong> {r.why}. <span className="muted">Rule out first: {r.rule_out_first}.</span></li>
                  ))}
                </ul>
              </div>
            )}
            {bill.checks.ok && <div className="muted">The lines add up to the bill total.</div>}
          </>
        )}
      </section>

      <section className="card grid">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ margin: 0 }}>2. The policy</h2>
          <button className="ghost" onClick={loadDemoPolicy}>Fill with a synthetic policy</button>
        </div>
        <div className="row">
          <label>Policy name or source<br /><input value={p.source} onChange={(e) => set("source", e.target.value)} placeholder="Insurer, product, version" /></label>
          <label>Sum insured<br /><input inputMode="decimal" value={p.sum_insured} onChange={(e) => set("sum_insured", e.target.value)} /></label>
          <label>Already used this year<br /><input inputMode="decimal" value={p.used} onChange={(e) => set("used", e.target.value)} /></label>
          <label>Co-pay %<br /><input inputMode="decimal" value={p.copay} onChange={(e) => set("copay", e.target.value)} /></label>
        </div>
        <div className="row">
          <label>Room rent cap per day<br /><input inputMode="decimal" value={p.cap} onChange={(e) => set("cap", e.target.value)} placeholder="blank = no cap" /></label>
          <label>Room days<br /><input inputMode="numeric" value={p.days} onChange={(e) => set("days", e.target.value)} placeholder="blank = read from bill" /></label>
          <label className="row"><input type="checkbox" checked={p.tax} onChange={(e) => set("tax", e.target.checked)} /> Tax is payable</label>
        </div>
        <label className="row"><input type="checkbox" checked={p.prop} onChange={(e) => set("prop", e.target.checked)} />
          Policy applies proportionate deduction when room rent is above the cap</label>
        {p.prop && (
          <div className="row" role="group" aria-label="Categories scaled by the proportionate deduction">
            <span className="muted">Scaled categories:</span>
            {CATS.filter((c) => c !== "room").map((c) => (
              <label key={c} className="row"><input type="checkbox" checked={p.propCats.includes(c)}
                onChange={(e) => set("propCats", e.target.checked ? [...p.propCats, c] : p.propCats.filter((x) => x !== c))} /> {c}</label>
            ))}
          </div>
        )}
        <div className="row" style={{ alignItems: "flex-start" }}>
          <label style={{ flex: 1, minWidth: 260 }}>Sub-limits, one per line (category=amount)<br />
            <textarea rows={3} value={p.subLimits} onChange={(e) => set("subLimits", e.target.value)} placeholder="pharmacy=8000" /></label>
          <label style={{ flex: 1, minWidth: 260 }}>Non-payable items from the policy, one per line (words | clause)<br />
            <textarea rows={3} value={p.nonPayable} onChange={(e) => set("nonPayable", e.target.value)} placeholder="registration|admission kit | Schedule item 4" /></label>
        </div>
        <p className="muted" style={{ margin: 0 }}>Nothing is excluded unless you list it here. Take these values from the actual policy wording and schedule.</p>
        <div className="row"><button className="primary" disabled={busy || !bill || bill.items.length === 0} onClick={run}>Work out the estimate</button></div>
      </section>

      {calc && (
        <section className="card grid" aria-live="polite">
          <h2 style={{ margin: 0 }}>3. Estimate</h2>
          <div className="row" style={{ gap: 24 }}>
            <div><div className="muted">Billed (lines)</div><strong>{money(calc.totals.billed)}</strong></div>
            <div><div className="muted">Allowed before co-pay</div><strong>{money(calc.totals.allowed_before_copay)}</strong></div>
            <div><div className="muted">Co-pay</div><strong>{money(calc.totals.copay)}</strong></div>
            <div><div className="muted">Estimated payable</div><strong style={{ fontSize: 22 }}>{money(calc.totals.payable)}</strong></div>
            <div><div className="muted">Patient share</div><strong>{money(calc.totals.patient_share)}</strong></div>
          </div>
          {calc.warnings.map((w, k) => <div key={k} className="err" role="status">{w}</div>)}
          <h3 style={{ margin: "6px 0 0" }}>How it was worked out</h3>
          <table className="t">
            <thead><tr><th>Step</th><th>Calculation</th><th>Source</th></tr></thead>
            <tbody>{calc.steps.map((s, k) => <tr key={k}><td>{s.step}</td><td style={{ fontFamily: "var(--mono)", fontSize: 12.5 }}>{s.formula}</td><td className="muted">{s.clause}</td></tr>)}</tbody>
          </table>
          <h3 style={{ margin: "6px 0 0" }}>Line by line</h3>
          <table className="t">
            <thead><tr><th>Item</th><th style={{ textAlign: "right" }}>Billed</th><th style={{ textAlign: "right" }}>Allowed</th><th>Why</th></tr></thead>
            <tbody>{calc.lines.map((l, k) => (
              <tr key={k}><td>{l.description}</td><td style={{ textAlign: "right" }}>{money(l.billed)}</td><td style={{ textAlign: "right" }}>{money(l.allowed)}</td>
                <td className="muted">{l.reasons.join("; ") || "Allowed in full"}</td></tr>))}
            </tbody>
          </table>
          <p className="muted" style={{ margin: 0 }}>{calc.disclaimer}</p>
        </section>
      )}
    </div>
  );
}
