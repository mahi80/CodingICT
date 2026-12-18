"use client";

// One run from a clinical note (and optionally a hospital bill) to a coded claim and a policy estimate.
// The server decides; this page shows each step's status. A claim the system is unsure about stops at a coder;
// after the coder finalises it in the review queue, "Check again" finishes the remaining steps without retyping.
import { useEffect, useState } from "react";
import Avatar, { type Mood } from "@/components/Avatar";
import SourceView, { type Block, type Item, type Page } from "@/components/SourceView";
import { fileNameHeader } from "@/lib/limits";

type Step = { step: string; status: string; detail: string; codes?: string[]; em?: { code: string } | null; warnings?: string[] };
type Totals = { billed: number; allowed_before_copay: number; copay: number; payable: number; patient_share: number };
type Run = {
  encounter_id: string; stage: "complete" | "needs_coder"; status?: string; steps: Step[];
  estimate: { totals: Totals; warnings: string[]; disclaimer: string } | null;
  claim_links: { fhir: string; x12: string } | null;
};
type Policy = { id: string; source: string | null; version: string | null; synthetic: boolean };
type Sample = { id: string; specialty: string; text: string };

const DEMO_BILL = `SYNTHETIC DEMO DATA - not a real patient
Demo Hospital (fictional)
Patient Name: Demo Patient 1
Policy No: DEMO-42643   TPA: Medi Assist
Room Rent (3 days) 13,500.00
Consultation fees 2,500.00
Pharmacy 8,750.00
Pathology and X-ray 1,650.00
Surgeon Fees 18,000.00
CGST/SGST 5% 2,220.00
Grand Total 46,620.00`;

const LABEL: Record<string, string> = { coding: "Coding", eligibility: "Eligibility", bill: "Bill", estimate: "Policy estimate", billing: "Send to billing" };
const TONE: Record<string, string> = { check: "#a86200", done: "#1f7a4d", queued: "#1f7a4d", needs_coder: "#a86200", blocked: "#b42318", skipped: "#6b7280", not_configured: "#6b7280" };
const STATUS: Record<string, string> = { check: "Read, check the findings", done: "Done", queued: "Queued", blocked: "Blocked", needs_coder: "Waiting for a coder", skipped: "Skipped", not_configured: "Not connected" };
const money = (n: number) => n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, { ...init, cache: "no-store" });
  if (!res.ok) {
    const j = await res.json().catch(() => null);
    throw new Error(typeof j?.detail === "string" ? j.detail : `The server answered ${res.status}.`);
  }
  return res.json();
}

export default function RunPage() {
  const [note, setNote] = useState("");
  const [dos, setDos] = useState("");
  const [billText, setBillText] = useState("");
  const [policyId, setPolicyId] = useState("");
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [run, setRun] = useState<Run | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [reader, setReader] = useState("auto");
  const [scan, setScan] = useState<{ text: string; pages: Page[]; blocks: Block[]; items: Item[] } | null>(null);
  const [llmOcr, setLlmOcr] = useState<{ ready: boolean; sends_images_off_site: boolean; model: string | null } | null>(null);
  const [ocria, setOcria] = useState<{ available: boolean; why_not: string | null } | null>(null);

  useEffect(() => {
    call<Policy[]>("/policies").then(setPolicies).catch(() => setPolicies([]));
    call<Sample[]>("/samples").then(setSamples).catch(() => setSamples([]));
    call<{ llm: { ready: boolean; sends_images_off_site: boolean; model: string | null } }>("/ingest/engines").then((e) => { setLlmOcr(e.llm); setOcria((e as unknown as { ocria?: { available: boolean; why_not: string | null } }).ocria ?? null); }).catch(() => setLlmOcr(null));
  }, []);

  async function readFile(f: File | undefined, expect: string, put: (t: string) => void) {
    if (!f) return;
    setErr(null); setBusy(true);
    try {
      const r = await call<{ text: string; route: string; reasons: string[]; class: { label: string };
        layout: { pages?: Page[]; blocks?: Block[] }; record: { bill?: { items: Item[] } } }>(
        `/ingest/document?expect=${expect}&engine=${reader}`,      // the name in a header, never in the address
        { method: "POST", body: await f.arrayBuffer(), headers: fileNameHeader(f.name) });
      put(r.text);
      if (expect === "invoice") setScan(r.layout.pages?.length ? { text: r.text, pages: r.layout.pages, blocks: r.layout.blocks ?? [], items: r.record.bill?.items ?? [] } : null);
      const shown = r.reasons.filter((x) => !x.startsWith("no malware scanner"));
      if (r.route !== "auto") setErr(`Check the text before running: ${shown.join("; ")}.`);
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }

  async function start() {
    setErr(null); setBusy(true); setRun(null);
    try {
      const body = { text: note, date_of_service: dos || null, bill_text: billText.trim() || null, policy_id: policyId || null };
      setRun(await call<Run>("/e2e/run", { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }));
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }

  async function again() {
    if (!run) return;
    setErr(null); setBusy(true);
    try { setRun(await call<Run>(`/e2e/${encodeURIComponent(run.encounter_id)}`)); }
    catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }

  const mood: Mood = err ? "angry" : busy ? "thinking" : run?.stage === "complete" ? "happy" : run?.stage === "needs_coder" ? "worried" : "idle";

  return (
    <div className="grid" style={{ maxWidth: 980 }}>
      <div className="row" style={{ alignItems: "center", gap: 18, flexWrap: "nowrap" }}>
        <Avatar mood={mood} size={92} />
        <div>
        <h1>End-to-end run</h1>
        <p className="muted">From a clinical note, and a hospital bill if you have one, to a coded claim and a policy estimate. The run stops at a coder only when the system is unsure.</p>
        </div>
      </div>
      {err && <div className="err" role="alert">{err}</div>}

      <section className="card grid">
        <h2 style={{ margin: 0 }}>1. The note</h2>
        <div className="row">
          <label>Sample note<br />
            <select value="" onChange={(e) => { const s = samples.find((x) => x.id === e.target.value); if (s) setNote(s.text); }} aria-label="Load a sample note">
              <option value="">Load a synthetic sample</option>
              {samples.slice(0, 20).map((s) => <option key={s.id} value={s.id}>{s.id}: {s.specialty}</option>)}
            </select>
          </label>
          <label>Or upload the note<br /><input type="file" accept=".pdf,.docx,.txt,.png,.jpg,.jpeg,.tif,.tiff" onChange={(e) => readFile(e.target.files?.[0], "clinical_note", setNote)} /></label>
          <label>Scan reader<br />
            <select value={reader} onChange={(e) => setReader(e.target.value)} aria-label="Scan reader">
              <option value="auto">Default reader</option>
              <option value="tesseract">OCR (Tesseract, reads Hindi)</option>
              <option value="ocria" disabled={!ocria?.available} title={ocria?.why_not ?? ""}>OCRia-nano (printed text and tables)</option>
              <option value="ocria_check" disabled={!ocria?.available}>OCRia-nano, checked against Tesseract</option>
              <option value="llm" disabled={!llmOcr?.ready}>Vision model{llmOcr?.model ? ` (${llmOcr.model})` : ""}</option>
              <option value="both" disabled={!llmOcr?.ready}>Both, and compare</option>
            </select>
          </label>
          <label>Date of service<br /><input type="date" value={dos} onChange={(e) => setDos(e.target.value)} /></label>
        </div>
        {llmOcr?.ready && llmOcr.sends_images_off_site && reader !== "auto" && (
          <div className="err" role="status">The vision model runs outside this server: only upload synthetic or de-identified documents.</div>
        )}
        <textarea rows={9} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Paste the clinical note. Synthetic notes only on a demo deployment." aria-label="Clinical note" />
      </section>

      <section className="card grid">
        <h2 style={{ margin: 0 }}>2. Bill and policy (optional)</h2>
        <textarea rows={6} value={billText} onChange={(e) => setBillText(e.target.value)} placeholder="Paste the itemised hospital bill, or leave empty to code only." aria-label="Bill text" />
        <div className="row">
          <button className="ghost" onClick={() => setBillText(DEMO_BILL)}>Use a synthetic bill</button>
          <label>Or upload the bill<br /><input type="file" accept=".pdf,.docx,.txt,.png,.jpg,.jpeg,.tif,.tiff" onChange={(e) => readFile(e.target.files?.[0], "invoice", setBillText)} /></label>
          <label>Policy<br />
            <select value={policyId} onChange={(e) => setPolicyId(e.target.value)} aria-label="Policy">
              <option value="">No policy</option>
              {policies.map((p) => <option key={p.id} value={p.id}>{p.source ?? p.id}{p.synthetic ? " (synthetic)" : ""}</option>)}
            </select>
          </label>
        </div>
        {scan && (
          <details open>
            <summary>Where each value came from on the scanned bill</summary>
            <SourceView pages={scan.pages} blocks={scan.blocks} text={scan.text} items={scan.items} />
          </details>
        )}
        <div className="row"><button className="primary" disabled={busy || note.trim().length < 10} onClick={start}>{busy ? "Running" : "Run end to end"}</button></div>
      </section>

      {run && (
        <section className="card grid" aria-live="polite">
          <h2 style={{ margin: 0 }}>3. Result for {run.encounter_id}</h2>
          <table className="t">
            <thead><tr><th>Step</th><th>Status</th><th>Detail</th></tr></thead>
            <tbody>{run.steps.map((s) => (
              <tr key={s.step}>
                <td>{LABEL[s.step] ?? s.step}</td>
                <td style={{ color: TONE[s.status] ?? "inherit", fontWeight: 600 }}>{STATUS[s.status] ?? s.status}</td>
                <td className="muted">{s.detail}{s.codes?.length ? `: ${s.codes.join(", ")}${s.em ? `, E/M ${s.em.code}` : ""}` : ""}</td>
              </tr>))}
            </tbody>
          </table>
          {run.steps.flatMap((s) => s.warnings ?? []).map((w, k) => <div key={k} className="err" role="status">{w}</div>)}
          {run.stage === "needs_coder" && (
            <div className="row">
              <a className="primary" href="/queue">Open the review queue</a>
              <button disabled={busy} onClick={again}>Check again after review</button>
            </div>
          )}
          {run.estimate && (
            <>
              <div className="row" style={{ gap: 24 }}>
                <div><div className="muted">Billed (lines)</div><strong>{money(run.estimate.totals.billed)}</strong></div>
                <div><div className="muted">Allowed before co-pay</div><strong>{money(run.estimate.totals.allowed_before_copay)}</strong></div>
                <div><div className="muted">Estimated payable</div><strong style={{ fontSize: 22 }}>{money(run.estimate.totals.payable)}</strong></div>
                <div><div className="muted">Patient share</div><strong>{money(run.estimate.totals.patient_share)}</strong></div>
              </div>
              {run.estimate.warnings.map((w, k) => <div key={k} className="err" role="status">{w}</div>)}
              <p className="muted" style={{ margin: 0 }}>{run.estimate.disclaimer} Open Bill and policy for the step-by-step working.</p>
            </>
          )}
          {run.claim_links && (
            <div className="row">
              <a href={`/api${run.claim_links.fhir}`} target="_blank" rel="noreferrer">Claim as FHIR</a>
              <a href={`/api${run.claim_links.x12}`} target="_blank" rel="noreferrer">Claim as X12 837P</a>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
