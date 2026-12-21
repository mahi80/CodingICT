"use client";

// Cases: every document of one hospital visit in one place. Uploads are matched by hospital ID, ABHA number,
// or name plus admission date; a scan holding several patients is split by page. Anything uncertain is flagged.
// A file another system posted (Connections) is filed here the same way and says which system sent it.
// /cases?id=<case id> opens that case.
import { useCallback, useEffect, useState } from "react";
import { fileNameHeader } from "@/lib/limits";

type Doc = { sha256: string; filename: string; type: string; pages: number[] | null; matched_by: string; at: number; identity: Record<string, string | null>; sender?: string };
type Case = { id: string; created: number; patient: string | null; hospital_id: string | null; abha: string | null; admission: string | null; flags: string[]; documents: number };
type Full = Omit<Case, "documents"> & { documents: Doc[] };
type Seg = { case_id: string; patient: string | null; pages: number[]; how: string; duplicate: boolean; conflict: boolean; new: boolean };

type Issue = { file: string | null; issue: string };
type Suggestion = { case_id: string; patient: string | null; hospital_id: string | null; admission: string | null; documents: number; why: string[] };
type Pending = { file: string; sha256: string; reasons: string[]; suggestions: Suggestion[]; read_as: Record<string, string | null> };
type Confirm = { file: string; sha256: string; case_id: string; patient: string | null; conflict: string };
type BundleFile = { name: string; type?: string; case_id?: string; how?: string; refused?: string; duplicate?: boolean; other_patient?: string };
type Bundle = {
  bundle: string; case_id: string | null; patient: { name: string | null; hospital_id: string | null; abha: string | null };
  files: BundleFile[]; skipped: { name: string; why: string }[];
  report: { status: "ready" | "check" | "needs_fixing"; needs_fixing: Issue[]; check: Issue[]; admission: string | null; discharge: string | null };
};

const TYPE: Record<string, string> = {
  invoice: "Bill", clinical_note: "Clinical note", discharge_summary: "Discharge summary", lab_report: "Lab report",
  authorisation: "Pre-authorisation", policy: "Policy", prescription: "Prescription",
};
const STATUS: Record<Bundle["report"]["status"], { label: string; color: string }> = {
  ready: { label: "Ready", color: "#1d7a3a" },
  check: { label: "Ready, with points to check", color: "#a86200" },
  needs_fixing: { label: "Needs fixing before the claim", color: "#b42318" },
};

export default function CasesPage() {
  const [list, setList] = useState<Case[]>([]);
  const [sel, setSel] = useState<Full | null>(null);
  const [log, setLog] = useState<{ file: string; segs: Seg[]; reasons: string[] }[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [pending, setPending] = useState<Pending[]>([]);
  const [confirm, setConfirm] = useState<Confirm | null>(null);

  const load = useCallback(async () => {
    const r = await fetch("/api/ingest/cases", { cache: "no-store" });
    if (r.ok) setList(await r.json());
  }, []);
  useEffect(() => { load(); }, [load]);

  async function open(id: string) {
    const r = await fetch(`/api/ingest/cases/${encodeURIComponent(id)}`, { cache: "no-store" });
    if (r.ok) setSel(await r.json());
  }
  useEffect(() => {      // a link from the Connections page names the case to open
    const id = new URLSearchParams(window.location.search).get("id");
    if (id && /^case-[0-9a-f]{10}$/.test(id)) open(id);
  }, []);

  async function upload(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true); setErr(null);
    const out: typeof log = [];
    for (const f of Array.from(files)) {
      // The name goes in a header, never in the address: an address ends up in request logs.
      const r = await fetch("/api/ingest/document?assemble=true&ask=true", { method: "POST", body: await f.arrayBuffer(), headers: fileNameHeader(f.name) });
      const j = await r.json().catch(() => null);
      if (!r.ok) { setErr(`${f.name}: ${typeof j?.detail === "string" ? j.detail : `the server answered ${r.status}`}`); continue; }
      if (j.assembly.needs_choice) {
        const p: Pending = { file: f.name, sha256: j.assembly.document.sha256, reasons: j.assembly.reasons,
          suggestions: j.assembly.suggestions, read_as: j.assembly.identity };
        setPending((x) => [p, ...x.filter((y) => y.sha256 !== p.sha256)]);
        continue;
      }
      out.push({ file: f.name, segs: j.assembly.segments, reasons: j.assembly.reasons });
    }
    setLog((l) => [...out, ...l]);
    setBusy(false);
    await load();
  }

  // The uploader files a document whose patient was not certain, or opens a new case for it.
  async function fileInto(sha256: string, caseId: string | null, force = false) {
    setErr(null);
    const url = caseId ? `/api/ingest/cases/${encodeURIComponent(caseId)}/documents` : "/api/ingest/cases/new";
    const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ sha256, confirm: force }) });
    const j = await r.json().catch(() => null);
    if (r.status === 409 && caseId && !force) {
      const p = pending.find((x) => x.sha256 === sha256);
      setConfirm({ file: p?.file ?? "this file", sha256, case_id: caseId, patient: list.find((c) => c.id === caseId)?.patient ?? null,
        conflict: typeof j?.detail === "string" ? j.detail : "this file names another patient" });
      return;
    }
    if (!r.ok) { setErr(typeof j?.detail === "string" ? j.detail : `the server answered ${r.status}`); return; }
    setPending((x) => x.filter((y) => y.sha256 !== sha256));
    setConfirm(null);
    await load();
    open(j.case_id);
  }

  // "Add a document to this case": the uploader names the patient; a file naming someone else waits for a yes.
  async function addToCase(caseId: string, files: FileList | null) {
    const f = files?.[0];
    if (!f) return;
    setBusy(true); setErr(null);
    const r = await fetch(`/api/ingest/document?assemble=true&case_id=${encodeURIComponent(caseId)}`,
      { method: "POST", body: await f.arrayBuffer(), headers: fileNameHeader(f.name) });
    const j = await r.json().catch(() => null);
    setBusy(false);
    if (!r.ok) { setErr(`${f.name}: ${typeof j?.detail === "string" ? j.detail : `the server answered ${r.status}`}`); return; }
    if (j.assembly.needs_confirm) {
      setConfirm({ file: f.name, sha256: j.assembly.document.sha256, case_id: caseId, patient: j.assembly.patient, conflict: j.assembly.reasons[0] });
      return;
    }
    await load();
    open(caseId);
  }

  async function uploadBundle(files: FileList | null) {
    const f = files?.[0];
    if (!f) return;
    setBusy(true); setErr(null); setBundle(null);
    const r = await fetch("/api/ingest/bundle", { method: "POST", body: await f.arrayBuffer(), headers: fileNameHeader(f.name) });
    const j = await r.json().catch(() => null);
    setBusy(false);
    if (!r.ok) { setErr(`${f.name}: ${typeof j?.detail === "string" ? j.detail : `the server answered ${r.status}`}`); return; }
    setBundle(j);
    await load();
    if (j.case_id) open(j.case_id);
  }

  return (
    <div className="grid" style={{ maxWidth: 1080 }}>
      <div>
        <h1>Cases</h1>
        <p className="muted">Upload every document from a hospital visit: notes, bills, lab reports, discharge summary. Each one is filed with the right patient by hospital ID, ABHA number, or name and admission date. A scan with several patients is split by page. Anything uncertain is flagged for a person. Synthetic documents only.</p>
      </div>
      <section className="card grid">
        <label className="row" style={{ gap: 12 }}>
          <span className="btn primary" role="button">{busy ? "Filing…" : "Upload documents"}</span>
          <input type="file" multiple hidden disabled={busy} onChange={(e) => { upload(e.target.files); e.target.value = ""; }}
            accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt,.docx,.xlsx" />
          <span className="muted small">PDF, image, Word, Excel or text; several at once</span>
        </label>
        <label className="row" style={{ gap: 12 }}>
          <span className="btn" role="button">{busy ? "Reading…" : "Upload patient bundle (.zip)"}</span>
          <input type="file" hidden disabled={busy} onChange={(e) => { uploadBundle(e.target.files); e.target.value = ""; }} accept=".zip" />
          <span className="muted small">One zip per patient stay: every file is read, filed in one case, and checked for gaps</span>
        </label>
        {bundle && (
          <div className="grid" aria-live="polite" style={{ gap: 8 }}>
            <div className="row" style={{ gap: 12, alignItems: "baseline" }}>
              <strong style={{ color: STATUS[bundle.report.status].color }}>{STATUS[bundle.report.status].label}</strong>
              <span className="muted small">{bundle.bundle} · {bundle.patient.name ?? "no patient name found"}
                {bundle.patient.hospital_id ? ` · ${bundle.patient.hospital_id}` : ""}
                {bundle.report.admission ? ` · ${bundle.report.admission} to ${bundle.report.discharge ?? "?"}` : ""}</span>
            </div>
            {bundle.report.needs_fixing.length > 0 && (
              <ul className="small" style={{ margin: 0, color: "#b42318" }}>
                {bundle.report.needs_fixing.map((i, k) => <li key={k}>{i.file ? `${i.file}: ` : ""}{i.issue}</li>)}
              </ul>)}
            {bundle.report.check.length > 0 && (
              <ul className="small" style={{ margin: 0, color: "#a86200" }}>
                {bundle.report.check.map((i, k) => <li key={k}>{i.file ? `${i.file}: ` : ""}{i.issue}</li>)}
              </ul>)}
            <table className="t small">
              <thead><tr><th>File</th><th>Read as</th><th>Filed</th></tr></thead>
              <tbody>{bundle.files.map((f) => (
                <tr key={f.name}>
                  <td>{f.name}</td>
                  <td>{f.refused ? <span style={{ color: "#b42318" }}>not read</span> : TYPE[f.type ?? ""] ?? f.type}</td>
                  <td className="muted">{f.refused ?? (f.other_patient ? `another patient: ${f.other_patient}` : f.duplicate ? "already filed" : f.how)}</td>
                </tr>))}
                {bundle.skipped.map((s) => <tr key={s.name}><td>{s.name}</td><td style={{ color: "#b42318" }}>skipped</td><td className="muted">{s.why}</td></tr>)}
              </tbody>
            </table>
          </div>
        )}
        {err && <div className="err" role="alert">{err}</div>}
        {confirm && (
          <div className="card grid" role="alertdialog" aria-label="Confirm the patient" style={{ borderColor: "#b42318", gap: 8 }}>
            <strong style={{ color: "#b42318" }}>{confirm.file}: {confirm.conflict}</strong>
            <div className="row" style={{ gap: 8 }}>
              <button className="btn" onClick={() => fileInto(confirm.sha256, confirm.case_id, true)}>
                Add to {confirm.patient ?? confirm.case_id} anyway</button>
              <button className="ghost" onClick={() => setConfirm(null)}>Cancel</button>
            </div>
          </div>
        )}
        {pending.map((p) => (
          <div key={p.sha256} className="card grid" style={{ gap: 8, borderColor: "#a86200" }}>
            <div><strong>{p.file}</strong>: which patient is this? <span className="muted small">{p.reasons.join("; ")}.
              {p.read_as.name ? ` Read as ${p.read_as.name}${p.read_as.hospital_id ? `, ${p.read_as.hospital_id}` : ""}.` : ""} Nothing is filed until you choose.</span></div>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              {p.suggestions.map((s) => (
                <button key={s.case_id} className="btn" onClick={() => fileInto(p.sha256, s.case_id)} title={s.why.join("; ")}>
                  File in {s.patient ?? s.case_id}{s.hospital_id ? ` (${s.hospital_id})` : ""}
                  <span className="muted small" style={{ display: "block", fontWeight: 400 }}>{s.why.join(" · ")}</span>
                </button>))}
              <button className="ghost" onClick={() => fileInto(p.sha256, null)}>New patient (open a case)</button>
            </div>
          </div>
        ))}
        {log.length > 0 && (
          <table className="t small">
            <thead><tr><th>File</th><th>Filed in</th><th>How</th><th>Needs a person</th></tr></thead>
            <tbody>{log.flatMap((l) => l.segs.map((s, k) => (
              <tr key={l.file + k}>
                <td>{l.file}{s.pages.length && l.segs.length > 1 ? ` (pages ${s.pages.join(", ")})` : ""}</td>
                <td><button className="ghost" style={{ padding: "1px 8px" }} onClick={() => open(s.case_id)}>{s.patient ?? s.case_id}</button></td>
                <td>{s.duplicate ? "already filed" : s.how}</td>
                <td style={{ color: l.reasons.length ? "#a86200" : undefined }}>{k === 0 ? (l.reasons.join("; ") || "no") : ""}</td>
              </tr>)))}
            </tbody>
          </table>
        )}
      </section>
      <div className="grid g2" style={{ alignItems: "start" }}>
        <section className="card">
          <table className="t">
            <thead><tr><th>Patient</th><th>Hospital ID</th><th>Admission</th><th style={{ textAlign: "right" }}>Documents</th></tr></thead>
            <tbody>
              {list.map((c) => (
                <tr key={c.id} className={`click ${sel?.id === c.id ? "sel" : ""}`} onClick={() => open(c.id)}>
                  <td>{c.patient ?? <span className="muted">no name found</span>}{c.flags.length > 0 && <div className="small" style={{ color: "#a86200" }}>{c.flags.length} to check</div>}</td>
                  <td className="mono small">{c.hospital_id ?? c.abha ?? "-"}</td>
                  <td>{c.admission ?? "-"}</td>
                  <td style={{ textAlign: "right" }}>{c.documents}</td>
                </tr>))}
              {!list.length && <tr><td colSpan={4} className="muted">No cases yet. Upload documents to start.</td></tr>}
            </tbody>
          </table>
        </section>
        {sel && (
          <section className="card grid" aria-live="polite">
            <h2 style={{ margin: 0 }}>{sel.patient ?? "Unnamed patient"}</h2>
            <div className="muted small">{[sel.hospital_id && `Hospital ID ${sel.hospital_id}`, sel.abha && `ABHA ${sel.abha}`, sel.admission && `admitted ${sel.admission}`].filter(Boolean).join(" · ")}</div>
            {sel.flags.map((f, i) => <div key={i} className="err" role="status">{f}</div>)}
            <label className="row" style={{ gap: 12 }}>
              <span className="btn" role="button">{busy ? "Reading…" : "Add a document to this case"}</span>
              <input type="file" hidden disabled={busy} onChange={(e) => { addToCase(sel.id, e.target.files); e.target.value = ""; }}
                accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt,.docx,.xlsx" />
              <span className="muted small">A file left out of the zip; you say whose it is</span>
            </label>
            <table className="t small">
              <thead><tr><th>Document</th><th>Type</th><th>Filed by</th></tr></thead>
              <tbody>{sel.documents.map((d) => (
                <tr key={d.sha256 + (d.pages ?? []).join()}>
                  <td>{d.filename}{d.pages ? ` (pages ${d.pages.join(", ")})` : ""}{d.sender && <div className="muted">sent by {d.sender.replace(/^system:/, "")}</div>}</td>
                  <td>{TYPE[d.type] ?? d.type}</td><td className="muted">{d.matched_by}</td>
                </tr>))}
              </tbody>
            </table>
          </section>
        )}
      </div>
    </div>
  );
}
