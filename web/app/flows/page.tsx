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

  async function create() {
    const name = prompt("Name for the new flow", "My coding flow");
    if (!name) return;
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
    if (!confirm(`Delete flow ${id}?`)) return;
    await api.deleteFlow(id);
    load();
  }

  return (
    <>
      <div className="header">
        <div>
          <h1>Flow builder</h1>
          <div className="muted">Each flow is a coding policy you build by dragging and dropping steps. When it runs, it compiles to a LangGraph graph.</div>
        </div>
        <button className="primary" onClick={create}>+ New flow</button>
      </div>
      {err && <div className="err">{err}</div>}
      <div className="grid g2">
        {flows.map((f) => (
          <div key={f.id} className="card">
            <div className="row">
              <h2 style={{ margin: 0 }}><Link href={`/flows/${f.id}`}>{f.name}</Link></h2>
              <span className="spacer" />
              {f.valid ? <span className="badge good">valid</span> : <span className="badge crit">needs fixes</span>}
            </div>
            <p className="muted small" style={{ marginTop: 6 }}>{f.description || "No description."}</p>
            <div className="row small muted">
              <span className="mono">{f.id}</span>·<span>{f.nodes} nodes</span>·<span>model {f.model}</span>·
              <span>updated {new Date(f.updated * 1000).toLocaleString()}</span>
            </div>
            <div className="row" style={{ marginTop: 10 }}>
              <Link href={`/flows/${f.id}`}><button>Open editor</button></Link>
              <button onClick={() => duplicate(f.id)}>Duplicate</button>
              <button className="danger" onClick={() => remove(f.id)}>Delete</button>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
