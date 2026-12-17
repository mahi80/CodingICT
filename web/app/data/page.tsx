"use client";

import { useCallback, useEffect, useState } from "react";
import { api, pct, type Dataset, type Job, type ModelInfo } from "@/lib/api";

const TEMPLATE_JSONL = [
  { id: "1001", specialty: "Primary care", em: "99214", codes: ["E11.22", "N18.31", "Z79.84"],
    text: "VISIT TYPE: Established patient office visit\nASSESSMENT AND PLAN:\n1. Type 2 diabetes with CKD stage 3a - worsening. Increase metformin." },
  { id: "1002", specialty: "Urgent care", em: "99213", codes: ["J06.9"],
    text: "VISIT TYPE: Established patient office visit\nASSESSMENT AND PLAN:\n1. Viral upper respiratory infection - acute, uncomplicated. Supportive care, OTC analgesics." },
].map((r) => JSON.stringify(r)).join("\n");

const TEMPLATE_CSV = `id,specialty,em,codes,text
1001,Primary care,99214,"E11.22;N18.31;Z79.84","VISIT TYPE: Established patient office visit
ASSESSMENT AND PLAN:
1. Type 2 diabetes with CKD stage 3a - worsening. Increase metformin."
`;

function download(name: string, content: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type: "text/plain" }));
  a.download = name;
  a.click();
}

export default function DataPage() {
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [upload, setUpload] = useState<{ name: string; summary: Record<string, unknown>; preview: { text: string; codes: string[]; em: string | null; specialty: string }[] } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [train, setTrain] = useState({ dataset: "synthetic", model_name: "", epochs: 10, n: 12000, target_precision: 0.98 });

  const load = useCallback(() => {
    api.datasets().then(setDatasets).catch((e) => setErr(e.message));
    api.models().then(setModels).catch(() => {});
    api.jobs().then(setJobs).catch(() => {});
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!jobs.some((j) => j.status === "running")) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [jobs, load]);

  async function onFile(f: File) {
    setErr(null); setBusy(true);
    try {
      const ext = f.name.split(".").pop()?.toLowerCase() ?? "";
      if (!["csv", "jsonl", "json"].includes(ext)) throw new Error("Use a .csv, .jsonl or .json file");
      const r = await api.uploadDataset(f.name.replace(/\.[^.]+$/, ""), ext, await f.text());
      setUpload(r);
      setTrain((t) => ({ ...t, dataset: r.name, model_name: `${r.name}-v1` }));
      load();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  async function startTraining() {
    setErr(null);
    try {
      await api.train({ ...train, model_name: train.model_name || `${train.dataset}-v1` });
      load();
    } catch (e) { setErr((e as Error).message); }
  }

  return (
    <>
      <div className="header">
        <div>
          <h1>Data &amp; training</h1>
          <div className="muted">Bring your own labeled encounters. Training builds a new model version: transformer, TF-IDF baseline, router and thresholds. Point any flow at it.</div>
        </div>
      </div>
      {err && <div className="err" style={{ marginBottom: 12 }}>{err}</div>}

      <div className="grid g2">
        <div className="card">
          <h2>1 · Upload labeled data</h2>
          <p className="small">One row per encounter. Required: <span className="mono">text</span> (the note) and <span className="mono">codes</span> (the ICD-10-CM codes a certified coder billed).
            Optional: <span className="mono">em</span>, <span className="mono">specialty</span>, <span className="mono">concepts</span>, <span className="mono">id</span>. You need at least 60 rows; a few thousand per specialty gives useful accuracy.</p>
          <div className="row" style={{ margin: "10px 0" }}>
            <input type="file" accept=".csv,.jsonl,.json" disabled={busy} onChange={(e) => e.target.files?.[0] && onFile(e.target.files[0])} style={{ width: "auto" }} />
            <button onClick={() => download("template.jsonl", TEMPLATE_JSONL)}>JSONL template</button>
            <button onClick={() => download("template.csv", TEMPLATE_CSV)}>CSV template</button>
          </div>
          <p className="small muted">De-identify notes (HIPAA Safe Harbor or expert determination) before uploading, and run the service inside your own secure environment.</p>
          {upload && (
            <div className="okbox small">
              Stored as <b>{upload.name}</b>: {String(upload.summary.usable)} usable of {String(upload.summary.records)} rows, {String(upload.summary.distinct_codes)} distinct codes, {String(upload.summary.with_em)} with E/M.
              <table className="t" style={{ marginTop: 8 }}><tbody>
                {upload.preview.map((p, i) => (
                  <tr key={i}><td className="small">{p.text.slice(0, 120)}…</td><td className="mono small">{p.codes.join(" ")}</td><td className="mono small">{p.em ?? ""}</td></tr>
                ))}
              </tbody></table>
            </div>
          )}
          <h3 style={{ marginTop: 14 }}>Datasets</h3>
          <table className="t">
            <thead><tr><th>Name</th><th>Format</th><th className="num">Usable rows</th><th className="num">Codes</th></tr></thead>
            <tbody>{datasets.map((d) => (
              <tr key={d.name}><td>{d.name}</td><td>{d.format}</td><td className="num">{String(d.summary?.usable ?? "–")}</td><td className="num">{String(d.summary?.distinct_codes ?? "–")}</td></tr>
            ))}</tbody>
          </table>
        </div>

        <div className="card">
          <h2>2 · Train a model version</h2>
          <div className="grid g2" style={{ gap: 10 }}>
            <label className="field"><span>Dataset</span>
              <select value={train.dataset} onChange={(e) => setTrain({ ...train, dataset: e.target.value })}>
                {datasets.map((d) => <option key={d.name} value={d.name}>{d.name}</option>)}
              </select>
            </label>
            <label className="field"><span>Model version name</span>
              <input value={train.model_name} placeholder={`${train.dataset}-v1`} onChange={(e) => setTrain({ ...train, model_name: e.target.value })} />
            </label>
            <label className="field"><span>Transformer epochs</span>
              <input type="number" min={1} max={100} value={train.epochs} onChange={(e) => setTrain({ ...train, epochs: Number(e.target.value) })} />
            </label>
            <label className="field"><span>Target precision for auto-coding</span>
              <input type="number" step={0.005} min={0.5} max={0.999} value={train.target_precision} onChange={(e) => setTrain({ ...train, target_precision: Number(e.target.value) })} />
            </label>
            {train.dataset === "synthetic" && (
              <label className="field"><span>Synthetic encounters</span>
                <input type="number" min={300} step={500} value={train.n} onChange={(e) => setTrain({ ...train, n: Number(e.target.value) })} />
              </label>
            )}
          </div>
          <button className="primary" onClick={startTraining} disabled={jobs.some((j) => j.status === "running")}>Start training</button>
          <span className="small muted"> Runs in the background: 2/3 train · 1/6 router calibration · 1/6 held-out test.</span>

          <h3 style={{ marginTop: 16 }}>Jobs</h3>
          {jobs.length === 0 && <div className="small muted">No training jobs yet.</div>}
          {jobs.slice(0, 4).map((j) => (
            <div key={j.id} style={{ marginBottom: 10 }}>
              <div className="row small">
                <span className="mono">{j.id}</span>
                <span className={`badge ${j.status === "succeeded" ? "good" : j.status === "failed" ? "crit" : "warn"}`}>{j.status}</span>
                <span className="muted">{j.dataset} → {j.model} · {new Date(j.started * 1000).toLocaleTimeString()}</span>
              </div>
              {j.status !== "succeeded" && <pre className="log">{j.log_tail.join("\n") || "starting…"}</pre>}
            </div>
          ))}
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <h2>3 · Model versions</h2>
        <table className="t">
          <thead><tr><th>Version</th><th>Data</th><th className="num">Train / dev / test</th><th className="num">Claim accuracy</th><th className="num">Automation</th><th className="num">Auto-coded accuracy</th><th>Trained</th></tr></thead>
          <tbody>{models.map((m) => (
            <tr key={m.name}>
              <td><a href={`/metrics?model=${m.name}`}>{m.name}</a></td>
              <td>{m.dataset?.source ?? "?"}{m.dataset?.synthetic ? <span className="badge" style={{ marginLeft: 6 }}>synthetic</span> : null}</td>
              <td className="num">{m.dataset ? `${m.dataset.train} / ${m.dataset.dev} / ${m.dataset.test}` : "–"}</td>
              <td className="num">{pct(m.claim_accuracy)}</td>
              <td className="num">{pct(m.automation_rate)}</td>
              <td className="num">{pct(m.auto_accuracy)}</td>
              <td className="small">{new Date(m.trained_at * 1000).toLocaleString()}</td>
            </tr>
          ))}</tbody>
        </table>
        <p className="small muted" style={{ marginTop: 8 }}>To use a version, open a flow in the Flow builder and choose it under <i>Flow settings → Model version</i>.</p>
      </div>
    </>
  );
}
