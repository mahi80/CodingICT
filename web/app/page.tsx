"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import ResultView from "@/components/ResultView";
import { api, type EncounterView, type FlowSummary, type Sample } from "@/lib/api";

export default function Workbench() {
  const [flows, setFlows] = useState<FlowSummary[]>([]);
  const [flowId, setFlowId] = useState("autonomous-coding");
  const [payer, setPayer] = useState("none");
  const [dos, setDos] = useState("");
  const [samples, setSamples] = useState<Sample[]>([]);
  const [sample, setSample] = useState<Sample | null>(null);
  const [text, setText] = useState("");
  const [view, setView] = useState<EncounterView | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.flows().then(setFlows).catch((e) => setErr(String(e.message)));
    api.samples().then((s) => {
      setSamples(s);
      if (s[0]) { setSample(s[0]); setText(s[0].text); }
    }).catch(() => {});
  }, []);

  async function run() {
    setBusy(true); setErr(null);
    try { setView(await api.run(text, flowId, payer, dos)); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  const gold = sample && sample.text === text ? sample : null;
  const predicted = view?.result?.codes.map((c) => c.code) ?? [];
  const match = gold && view?.result
    ? new Set(predicted).size === new Set(gold.gold_codes).size && gold.gold_codes.every((c) => predicted.includes(c)) && view.result.em.code === gold.gold_em
    : null;

  return (
    <>
      <div className="header">
        <div>
          <h1>Coding workbench</h1>
          <div className="muted">Run a note through a flow. Each run is a LangGraph thread: auto-coded, or paused for a coder in the <Link href="/queue">review queue</Link>.</div>
        </div>
      </div>
      {err && <div className="err" style={{ marginBottom: 12 }}>{err}</div>}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="grid g3" style={{ gap: 12 }}>
          <label className="field"><span>Flow</span>
            <select value={flowId} onChange={(e) => setFlowId(e.target.value)}>
              {flows.map((f) => <option key={f.id} value={f.id} disabled={!f.valid}>{f.name}{f.valid ? "" : " (invalid)"}</option>)}
            </select>
          </label>
          <label className="field"><span>Sample note (held-out test set)</span>
            <select value={sample?.id ?? ""} onChange={(e) => { const s = samples.find((x) => x.id === e.target.value) ?? null; setSample(s); if (s) setText(s.text); setView(null); }}>
              {samples.map((s) => <option key={s.id} value={s.id}>{s.id} · {s.specialty}</option>)}
            </select>
          </label>
          <div className="field"><span className="small muted">Gold label (for samples)</span>
            <div className="row" style={{ marginTop: 6 }}>
              {gold ? <>{gold.gold_codes.map((c) => <span className="badge" key={c}>{c}</span>)}<span className="badge info">{gold.gold_em ?? "no E/M"}</span></> : <span className="muted small">custom note</span>}
              {match != null && (match ? <span className="badge good">matches gold</span> : <span className="badge crit">differs from gold</span>)}
            </div>
          </div>
        </div>
        <div className="row" style={{ gap: 12, marginTop: 10 }}>
          <label className="field" style={{ minWidth: 200 }}><span>Payer (claim edits)</span>
            <select value={payer} onChange={(e) => setPayer(e.target.value)}>
              <option value="none">Core edits only</option>
              <option value="demo-payer-a">Demo Payer A (fictional, from 2027-01-01)</option>
              <option value="demo-payer-b">Demo Payer B (fictional)</option>
            </select>
          </label>
          <label className="field"><span>Date of service</span>
            <input type="date" value={dos} onChange={(e) => setDos(e.target.value)} />
          </label>
          <span className="small muted" style={{ alignSelf: "end" }}>Edits run in flows that include a <i>Pre-bill claim edits</i> node, and on every final claim.</span>
        </div>
        <textarea rows={12} value={text} onChange={(e) => setText(e.target.value)} placeholder="Paste a clinical note..." />
        <div className="row" style={{ marginTop: 10 }}>
          <button className="primary" onClick={run} disabled={busy || text.length < 20}>{busy ? "Running…" : "Run flow"}</button>
          <span className="small muted">Uses synthetic notes only. Do not paste real patient information into a demo deployment.</span>
        </div>
      </div>
      {view && <ResultView view={view} />}
    </>
  );
}
