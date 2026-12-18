"use client";

// Upload a source document (PDF, scan, Word, text) or a CSV of notes. The server reads the file
// and says how far to trust it with a red / amber / green lamp; this panel shows that verdict
// before anything is coded. Files are sent as the raw request body, never stored.
import { useRef, useState } from "react";
import { api, type EncounterView } from "@/lib/api";
import { fileNameHeader } from "@/lib/limits";

type Finding = { id: string; severity: "hard" | "soft" | "info"; message: string; page: number | null };
type Quality = { status: "green" | "amber" | "red"; findings: Finding[] };
type DocResult = {
  kind: string; text: string; quality: Quality; ocr_available: boolean;
  pages: { page: number; method: "text" | "ocr"; confidence: number | null; chars: number }[];
};
type CsvRow = { row: number; encounter_id: string; specialty: string | null; text: string; chars: number; issues: string[]; status: "green" | "red" };
type CsvResult = { columns: string[]; note_column: string; count: number; usable: number; rows: CsvRow[]; quality: Quality };
type Outcome = { id: string; status: string; codes: string; em: string; error?: string };

const WORD = { green: "Good to code", amber: "Check the source", red: "Cannot code from this" } as const;
const COLOR = { green: "#2f8f4e", amber: "#e0a21a", red: "#cf4335" } as const;

function Lamp({ s }: { s: "green" | "amber" | "red" }) {
  return (
    <span className="lamp" role="img" aria-label={WORD[s]}>
      {(["red", "amber", "green"] as const).map((k) => <i key={k} className={k === s ? `on ${k}` : ""} />)}
    </span>
  );
}

type SasProgram = {
  formats: Record<string, Record<string, string>>; format_entries: number; icd10_codes: string[];
  libraries: { name: string; path: string }[]; datasets_read: string[]; datasets_written: string[];
  logic_rules: number; macros: string[]; not_converted: string[];
};

// The file's name goes in a header, never in the address: an address ends up in request logs (lib/limits.ts).
async function upload<T>(path: string, file: File): Promise<T> {
  const res = await fetch(`/api${path}`, { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream", ...fileNameHeader(file.name) }, cache: "no-store" });
  if (!res.ok) {
    let d: unknown = res.statusText;
    try { d = (await res.json()).detail; } catch { /* not JSON */ }
    throw new Error(typeof d === "string" ? d : "The file could not be read.");
  }
  return res.json() as Promise<T>;
}

export default function Intake({ onText, flowId, payer, dos }: {
  onText: (text: string, name: string) => void; flowId: string; payer: string; dos: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [doc, setDoc] = useState<DocResult | null>(null);
  const [csv, setCsv] = useState<CsvResult | null>(null);
  const [sas, setSas] = useState<SasProgram | null>(null);
  const [col, setCol] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [out, setOut] = useState<Outcome[]>([]);
  const [progress, setProgress] = useState<[number, number] | null>(null);
  const [drag, setDrag] = useState(false);

  async function pick(f: File | undefined, column?: string) {
    if (!f) return;
    setBusy(true); setErr(null); setDoc(null); setCsv(null); setSas(null); setOut([]); setName(f.name); setFile(f);
    try {
      const sasData = /\.(sas7bdat|xpt)$/i.test(f.name);
      if (/\.sas$/i.test(f.name)) {
        setSas(await upload<SasProgram>("/intake/sas-program", f));
      } else if (sasData || /\.csv$/i.test(f.name)) {
        const q = new URLSearchParams();
        if (column) q.set("note_column", column);
        const r = await upload<CsvResult>(`/intake/${sasData ? "sas" : "csv"}${q.size ? `?${q}` : ""}`, f);
        setCsv(r); setCol(r.note_column);
      } else {
        const r = await upload<DocResult>("/intake/document", f);
        setDoc(r);
        if (r.quality.status !== "red") onText(r.text, f.name);
      }
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  async function runAll() {
    if (!csv) return;
    const rows = csv.rows.filter((r) => r.status === "green");
    setOut([]); setProgress([0, rows.length]);
    const done: Outcome[] = [];
    for (const [i, r] of rows.entries()) {
      try {
        const v: EncounterView = await api.run(r.text, flowId, payer, dos);
        done.push({ id: r.encounter_id, status: v.status, codes: v.result?.codes.map((c) => c.code).join(", ") ?? "", em: v.result?.em.code ?? "" });
      } catch (e) { done.push({ id: r.encounter_id, status: "error", codes: "", em: "", error: (e as Error).message }); }
      setOut([...done]); setProgress([i + 1, rows.length]);
    }
    setProgress(null);
  }

  const q = doc?.quality ?? csv?.quality;
  return (
    <div className="intake">
      <div
        className={`drop${drag ? " over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); void pick(e.dataTransfer.files[0]); }}
      >
        <div>
          <strong>Upload a document</strong>
          <div className="small muted">PDF, scan (PNG, JPG, TIFF), Word, text, a CSV with one note per row, or SAS data (.sas7bdat, .xpt) and programs (.sas). Up to 12 MB and 30 pages.</div>
        </div>
        <button type="button" onClick={() => input.current?.click()} disabled={busy}>{busy ? "Reading…" : "Choose file"}</button>
        <input ref={input} type="file" hidden accept=".pdf,.docx,.txt,.csv,.png,.jpg,.jpeg,.tif,.tiff,.sas7bdat,.xpt,.sas"
          onChange={(e) => { void pick(e.target.files?.[0]); e.target.value = ""; }} />
      </div>
      {err && <div className="err" style={{ marginTop: 8 }}>{err}</div>}

      {q && (
        <div className="verdict" style={{ borderColor: COLOR[q.status] }}>
          <div className="row" style={{ gap: 10 }}>
            <Lamp s={q.status} />
            <strong>{WORD[q.status]}</strong>
            <span className="muted small">{name}</span>
          </div>
          {doc && (
            <div className="small muted" style={{ marginTop: 4 }}>
              {doc.pages.length} page{doc.pages.length === 1 ? "" : "s"}:{" "}
              {doc.pages.map((p) => `${p.page} ${p.method === "ocr" ? `scanned${p.confidence != null ? ` (${Math.round(p.confidence)}%)` : ""}` : "typed"}`).join(", ")}
            </div>
          )}
          {q.findings.length > 0 && (
            <ul className="findings">
              {q.findings.map((f, i) => <li key={i} className={f.severity}>{f.message}</li>)}
            </ul>
          )}
          {doc && q.status === "red" && <div className="small" style={{ marginTop: 6 }}>Nothing was loaded into the note box. Upload a clearer copy.</div>}
          {doc && q.status !== "red" && <div className="small muted" style={{ marginTop: 6 }}>The text is in the note box below. Edit it if the reading is wrong, then run the flow.</div>}
        </div>
      )}

      {sas && (
        <div className="verdict" style={{ borderColor: sas.not_converted.length ? COLOR.amber : COLOR.green }}>
          <strong>SAS program read</strong> <span className="muted small">{name}</span>
          <div className="small" style={{ marginTop: 6 }}>
            {sas.format_entries} lookup entries in {Object.keys(sas.formats).length} format(s), {sas.icd10_codes.length} ICD-10 code(s) mentioned
            {sas.datasets_read.length ? `, reads ${sas.datasets_read.slice(0, 4).join(", ")}` : ""}.
          </div>
          {sas.icd10_codes.length > 0 && <div className="row" style={{ marginTop: 6 }}>{sas.icd10_codes.slice(0, 24).map((c) => <span key={c} className="badge">{c}</span>)}</div>}
          {sas.not_converted.map((m, i) => <div key={i} className="small muted" style={{ marginTop: 4 }}>{m}</div>)}
        </div>
      )}
      {csv && (
        <div style={{ marginTop: 10 }}>
          <div className="row" style={{ gap: 10, marginBottom: 8 }}>
            <label className="small" style={{ display: "flex", gap: 6, alignItems: "center" }}>Note column
              <select value={col} onChange={(e) => { setCol(e.target.value); void pick(file ?? undefined, e.target.value); }}>
                {csv.columns.map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
            <span className="muted small">{csv.usable} of {csv.count} rows are usable</span>
            <span className="spacer" />
            <button className="primary" type="button" onClick={runAll} disabled={progress !== null || csv.usable === 0}>
              {progress ? `Running ${progress[0]} of ${progress[1]}…` : `Run ${csv.usable} encounter${csv.usable === 1 ? "" : "s"}`}
            </button>
          </div>
          <div className="tablewrap">
            <table>
              <thead><tr><th>Row</th><th>Encounter</th><th>Note</th><th>Result</th></tr></thead>
              <tbody>
                {csv.rows.slice(0, 50).map((r) => {
                  const o = out.find((x) => x.id === r.encounter_id);
                  return (
                    <tr key={r.row}>
                      <td>{r.row}</td>
                      <td>{r.encounter_id}</td>
                      <td className="small">{r.issues[0] ?? `${r.chars} characters`}</td>
                      <td className="small">
                        {r.status === "red" ? <span className="badge crit">Skipped</span>
                          : o ? (o.error ? <span className="badge crit">Failed</span>
                            : <><span className={`badge ${o.status === "finalized" ? "good" : "warn"}`}>{o.status === "finalized" ? "Coded" : "Needs a coder"}</span> {o.codes} {o.em}</>)
                          : <span className="muted">Ready</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {csv.rows.length > 50 && <div className="small muted">Showing the first 50 rows. All usable rows are run.</div>}
        </div>
      )}
    </div>
  );
}
