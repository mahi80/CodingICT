"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import FlowStrip from "@/components/FlowStrip";
import ResultView from "@/components/ResultView";
import Intake from "@/components/Intake";
import { api, type EncounterView, type FlowSummary, type Sample } from "@/lib/api";

function Workbench() {
  const params = useSearchParams();
  const [flows, setFlows] = useState<FlowSummary[]>([]);
  const [flowId, setFlowId] = useState(params.get("flow") ?? "autonomous-coding");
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
          <div className="muted">Run a note through a flow you built in the <Link href="/flows">flow builder</Link>. It is either coded automatically or paused for a coder in the <Link href="/queue">review queue</Link>.</div>
        </div>
      </div>
      {err && <div className="err" style={{ marginBottom: 12 }}>{err}</div>}
      <div className="runbar" style={{ marginBottom: 16 }}>
        <div className="card">
          <div className="row" style={{ marginBottom: 8 }}>
            <h2 style={{ margin: 0 }}>Clinical note</h2>
            <span className="spacer" />
            {gold ? <>{gold.gold_codes.map((c) => <span className="badge" key={c} title="Gold label">{c}</span>)}<span className="badge info">{gold.gold_em ?? "no E/M"}</span></> : <span className="muted small">Custom note</span>}
            {match != null && (match ? <span className="badge good">Matches gold</span> : <span className="badge crit">Differs from gold</span>)}
          </div>
          <Intake onText={(t) => { setText(t); setSample(null); setView(null); }} flowId={flowId} payer={payer} dos={dos} />
          <textarea rows={18} value={text} onChange={(e) => setText(e.target.value)} placeholder="Paste a clinical note, or pick a sample on the right." />
          <p className="small muted" style={{ marginTop: 8, marginBottom: 0 }}>Synthetic notes only. Do not paste real patient information into a demo deployment.</p>
        </div>
        <div className="card settings">
          <h2>Run settings</h2>
          <label className="field"><span>Flow</span>
            <select value={flowId} onChange={(e) => { setFlowId(e.target.value); setView(null); }}>
              {flows.map((f) => <option key={f.id} value={f.id} disabled={!f.valid}>{f.name}{f.valid ? "" : " (invalid)"}</option>)}
            </select>
          </label>
          <label className="field"><span>Sample note from the held-out test set</span>
            <select value={sample?.id ?? ""} onChange={(e) => { const s = samples.find((x) => x.id === e.target.value) ?? null; setSample(s); if (s) setText(s.text); setView(null); }}>
              {samples.map((s) => <option key={s.id} value={s.id}>{s.id}: {s.specialty}</option>)}
            </select>
          </label>
          <label className="field"><span>Payer for claim edits</span>
            <select value={payer} onChange={(e) => setPayer(e.target.value)}>
              <option value="none">Core edits only</option>
              <option value="medicare">Medicare (NCCI / MUE)</option>
              <option value="demo-payer-a">Demo Payer A (fictional, from 2027-01-01)</option>
              <option value="demo-payer-b">Demo Payer B (fictional)</option>
            </select>
          </label>
          <label className="field"><span>Date of service</span>
            <input type="date" value={dos} onChange={(e) => setDos(e.target.value)} />
          </label>
          <p className="small muted">Payer edits run in flows with a pre-bill claim edits step, and on every final claim.</p>
          <button className="primary wide" onClick={run} disabled={busy || text.length < 20}>{busy ? "Running…" : "Run flow"}</button>
        </div>
      </div>
      <FlowStrip flowId={flowId} trace={view?.trace} status={view?.status} waiting={view?.waiting_on} />
      {view && <ResultView view={view} />}
    </>
  );
}

export default function WorkbenchPage() {
  return <Suspense fallback={<div className="card">Loading…</div>}><Workbench /></Suspense>;
}
