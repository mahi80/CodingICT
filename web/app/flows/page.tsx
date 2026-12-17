"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type FlowSummary } from "@/lib/api";

export default function Flows() {
  const [flows, setFlows] = useState<FlowSummary[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const router = useRouter();
  const load = () => api.flows().then(setFlows).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);

  const [naming, setNaming] = useState(false);
  const [newName, setNewName] = useState("My coding flow");
  const [from, setFrom] = useState("");
  const [confirmId, setConfirmId] = useState<string | null>(null);

  async function create() {
    const name = newName.trim();
    if (!name) return;
    if (from) {
      const { flow } = await api.flow(from);
      const c = await api.createFlow({ ...flow, id: undefined, name, description: flow.description ?? "" });
      router.push(`/flows/${c.flow.id}`);
      return;
    }
    const r = await api.createFlow({
      name, description: "", settings: {},
      nodes: [
        { id: "note", type: "input.note", position: { x: 0, y: 120 }, config: {} },
        { id: "claim", type: "output.claim", position: { x: 700, y: 120 }, config: {} },
      ],
      edges: [],
    });
    router.push(`/flows/${r.flow.id}`);
  }

  async function duplicate(id: string) {
    const { flow } = await api.flow(id);
    const r = await api.createFlow({ ...flow, id: undefined, name: `${flow.name} (copy)` });
    router.push(`/flows/${r.flow.id}`);
  }

  async function remove(id: string) {
    await api.deleteFlow(id);
    setConfirmId(null);
    load();
  }

  return (
    <>
      <div className="header">
        <div>
          <h1>Flow builder</h1>
          <div className="muted">A flow is a coding policy. Drag steps onto a canvas and connect them: read the note, apply the guidelines, send unsure cases to a coder.</div>
        </div>
        {naming ? (
          <form className="row" onSubmit={(e) => { e.preventDefault(); void create(); }}>
            <input autoFocus aria-label="Flow name" value={newName} onChange={(e) => setNewName(e.target.value)} style={{ width: 240 }} />
            <select aria-label="Start from" value={from} onChange={(e) => setFrom(e.target.value)} style={{ width: 230 }}>
              <option value="">Start blank</option>
              {flows.filter((f) => f.valid).map((f) => <option key={f.id} value={f.id}>Start from: {f.name}</option>)}
            </select>
            <button className="primary" type="submit" disabled={!newName.trim()}>Create flow</button>
            <button type="button" className="ghost" onClick={() => setNaming(false)}>Cancel</button>
          </form>
        ) : (
          <button className="primary" onClick={() => setNaming(true)}>New flow</button>
        )}
      </div>
      {err && <div className="err">{err}</div>}
      <div className="grid g2">
        {flows.map((f) => (
          <div key={f.id} className="card flowcard">
            <div className="row">
              <h2 style={{ margin: 0 }}><Link href={`/flows/${f.id}`}>{f.name}</Link></h2>
              <span className="spacer" />
              {f.valid ? <span className="badge good">Valid</span> : <span className="badge crit">Needs fixes</span>}
            </div>
            <p className="muted small" style={{ marginTop: 6 }}>{f.description || "No description."}</p>
            <div className="meta">
              <span>{f.nodes} steps</span>
              <span>Model {f.model}</span>
              <span>Edited {new Date(f.updated * 1000).toLocaleString()}</span>
            </div>
            <div className="row" style={{ marginTop: "auto" }}>
              <Link href={`/flows/${f.id}`}><button className="primary">Open</button></Link>
              <button onClick={() => duplicate(f.id)}>Duplicate</button>
              <span className="spacer" />
              {confirmId === f.id ? (
                <>
                  <span className="small">Delete this flow?</span>
                  <button className="danger" onClick={() => remove(f.id)}>Delete</button>
                  <button className="ghost" onClick={() => setConfirmId(null)}>Keep</button>
                </>
              ) : (
                <button className="ghost danger" onClick={() => setConfirmId(f.id)}>Delete</button>
              )}
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
