"use client";

import {
  Background, Controls, Handle, MiniMap, Position, ReactFlow, ReactFlowProvider,
  addEdge, useEdgesState, useNodesState, useReactFlow,
  type Connection, type Edge, type Node, type NodeProps,
} from "@xyflow/react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  api, type EncounterView, type Flow, type ModelInfo, type PaletteField, type PaletteNode, type Problem, type Sample,
} from "@/lib/api";
import { Decision } from "@/components/ResultView";

type NodeData = {
  ptype: string;
  config: Record<string, unknown>;
  problems: Problem[];
  ran: boolean;
  port: string | null;
};
type FNode = Node<NodeData, "fnode">;

const CAT_VAR: Record<string, string> = {
  input: "var(--cat-input)", model: "var(--cat-model)", logic: "var(--cat-logic)",
  review: "var(--cat-review)", output: "var(--cat-output)",
};
const CAT_LABEL: Record<string, string> = {
  input: "Input", model: "Model", logic: "Logic", review: "Human", output: "Output",
};

// Palette lookup shared with the custom node renderer.
let PALETTE: Record<string, PaletteNode> = {};

function summarize(p: PaletteNode, cfg: Record<string, unknown>): string {
  const bits: string[] = [];
  for (const f of p.fields) {
    const v = cfg[f.name];
    if (v === undefined || v === null || v === "" || (Array.isArray(v) && f.name === "enabled" && v.length === (f.options?.length ?? 0))) continue;
    if (Array.isArray(v)) bits.push(`${f.label}: ${v.length ? v.join(", ") : "none"}`);
    else if (typeof v === "boolean") { if (v) bits.push(f.label); }
    else bits.push(`${f.label}: ${String(v)}`);
  }
  return bits.join(" · ");
}

function FlowNodeView({ data, selected }: NodeProps<FNode>) {
  const p = PALETTE[data.ptype];
  if (!p) return <div className="fnode err">Unknown node {data.ptype}</div>;
  const hasErr = data.problems.some((x) => x.level === "error");
  const cfg = summarize(p, data.config);
  return (
    <div className={`fnode ${selected ? "selected" : ""} ${hasErr ? "err" : ""} ${data.ran ? "ran" : ""}`}
         style={{ ["--c" as string]: CAT_VAR[p.category] }}>
      {p.inputs > 0 && <Handle type="target" position={Position.Left} style={{ top: 22 }} />}
      <div className="h">
        <span className="cat">{CAT_LABEL[p.category]}</span>
        {hasErr && <span className="badge crit" title={data.problems.map((x) => x.message).join("\n")}>!</span>}
        {data.ran && <span className="badge good">ran{data.port ? ` → ${data.port}` : ""}</span>}
      </div>
      <div className="t">{p.label}</div>
      {cfg && <div className="cfg">{cfg}</div>}
      {p.outputs.length === 1 && <Handle type="source" position={Position.Right} id={p.outputs[0]} style={{ top: 22 }} />}
      {p.outputs.length > 1 && (
        <div className="ports">
          {p.outputs.map((o) => (
            <div className="port" key={o}>
              {o}
              <Handle type="source" position={Position.Right} id={o} style={{ top: "50%" }} />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

const nodeTypes = { fnode: FlowNodeView };

function defaults(p: PaletteNode): Record<string, unknown> {
  const c: Record<string, unknown> = {};
  for (const f of p.fields) if (f.default !== null && f.default !== undefined) c[f.name] = f.default;
  return c;
}

function FieldInput({ f, value, onChange }: { f: PaletteField; value: unknown; onChange: (v: unknown) => void }) {
  if (f.type === "boolean")
    return (
      <label className="row small" style={{ marginBottom: 10 }}>
        <input type="checkbox" style={{ width: "auto" }} checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />
        {f.label}
      </label>
    );
  if (f.type === "multiselect") {
    const cur = Array.isArray(value) ? (value as string[]) : [];
    return (
      <div className="field" style={{ marginBottom: 10 }}>
        <span className="small muted">{f.label}</span>
        <div style={{ maxHeight: 220, overflow: "auto", border: "1px solid var(--border)", borderRadius: 8, padding: 6 }}>
          {(f.options ?? []).map((o) => (
            <label key={o} className="row small" style={{ gap: 6 }}>
              <input type="checkbox" style={{ width: "auto" }} checked={cur.includes(o)}
                     onChange={(e) => onChange(e.target.checked ? [...cur, o] : cur.filter((x) => x !== o))} />
              {o}
            </label>
          ))}
        </div>
      </div>
    );
  }
  return (
    <label className="field">
      <span>{f.label}</span>
      <input
        type={f.type === "number" ? "number" : "text"} step="any"
        value={value === null || value === undefined ? "" : String(value)}
        placeholder={f.help || ""}
        onChange={(e) => onChange(f.type === "number" ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value)}
      />
    </label>
  );
}

function Editor({ flowId }: { flowId: string }) {
  const [palette, setPalette] = useState<PaletteNode[]>([]);
  const [flow, setFlow] = useState<Flow | null>(null);
  const [nodes, setNodes, onNodesChange] = useNodesState<FNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [testText, setTestText] = useState("");
  const [testView, setTestView] = useState<EncounterView | null>(null);
  const [dirty, setDirty] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const wrapper = useRef<HTMLDivElement>(null);
  const { screenToFlowPosition } = useReactFlow();

  // ---------------------------------------------------------------- load
  useEffect(() => {
    Promise.all([api.palette(), api.flow(flowId), api.models()]).then(([pal, f, ms]) => {
      PALETTE = Object.fromEntries(pal.map((p) => [p.type, p]));
      setPalette(pal);
      setModels(ms);
      setFlow(f.flow);
      setProblems(f.problems);
      setNodes(f.flow.nodes.map((n) => ({
        id: n.id, type: "fnode", position: n.position ?? { x: 0, y: 0 },
        data: { ptype: n.type, config: { ...defaults(PALETTE[n.type] ?? ({ fields: [] } as unknown as PaletteNode)), ...n.config }, problems: [], ran: false, port: null },
      })));
      setEdges(f.flow.edges.map((e) => ({
        id: e.id ?? `${e.source}-${e.sourceHandle ?? "out"}-${e.target}`, source: e.source, target: e.target,
        sourceHandle: e.sourceHandle ?? PALETTE[f.flow.nodes.find((n) => n.id === e.source)?.type ?? ""]?.outputs[0],
        label: (PALETTE[f.flow.nodes.find((n) => n.id === e.source)?.type ?? ""]?.outputs.length ?? 0) > 1 ? e.sourceHandle ?? undefined : undefined,
      })));
      const model = f.flow.settings?.model;
      api.samples(model).then((s) => { setSamples(s); if (s[0]) setTestText(s[0].text); }).catch(() => {});
    }).catch((e) => setMsg({ ok: false, text: (e as Error).message }));
  }, [flowId, setNodes, setEdges]);

  const toFlow = useCallback((): Flow | null => {
    if (!flow) return null;
    return {
      ...flow,
      nodes: nodes.map((n) => ({ id: n.id, type: n.data.ptype, position: { x: Math.round(n.position.x), y: Math.round(n.position.y) }, config: n.data.config })),
      edges: edges.map((e) => ({ id: e.id, source: e.source, sourceHandle: e.sourceHandle ?? null, target: e.target })),
    };
  }, [flow, nodes, edges]);

  // ---------------------------------------------------------------- live validation
  const structureKey = useMemo(() => JSON.stringify({
    n: nodes.map((n) => [n.id, n.data.ptype, n.data.config]), e: edges.map((e) => [e.source, e.sourceHandle, e.target]),
  }), [nodes, edges]);
  useEffect(() => {
    const f = toFlow();
    if (!f || !palette.length) return;
    const t = setTimeout(() => {
      api.validateFlow(f).then((r) => {
        setProblems(r.problems);
        setNodes((ns) => ns.map((n) => {
          const ps = r.problems.filter((p) => p.node === n.id);
          return JSON.stringify(ps) === JSON.stringify(n.data.problems) ? n : { ...n, data: { ...n.data, problems: ps } };
        }));
      }).catch(() => {});
    }, 350);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [structureKey, palette.length]);

  // ---------------------------------------------------------------- editing
  const clearRun = useCallback(() => {
    setNodes((ns) => ns.map((n) => (n.data.ran ? { ...n, data: { ...n.data, ran: false, port: null } } : n)));
    setEdges((es) => es.map((e) => (e.className ? { ...e, className: undefined, animated: false } : e)));
  }, [setNodes, setEdges]);

  const onConnect = useCallback((c: Connection) => {
    const src = nodes.find((n) => n.id === c.source);
    const p = src ? PALETTE[src.data.ptype] : undefined;
    const handle = c.sourceHandle ?? p?.outputs[0] ?? "out";
    setEdges((es) => addEdge(
      { ...c, sourceHandle: handle, id: `${c.source}-${handle}-${c.target}`, label: (p?.outputs.length ?? 0) > 1 ? handle : undefined },
      es.filter((e) => !(e.source === c.source && (e.sourceHandle ?? "out") === handle)), // one edge per output port
    ));
    setDirty(true);
    clearRun();
  }, [nodes, setEdges, clearRun]);

  const onDragOver = useCallback((e: React.DragEvent) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; }, []);
  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    const type = e.dataTransfer.getData("application/codingict-node");
    const p = PALETTE[type];
    if (!p) return;
    if (type === "input.note" && nodes.some((n) => n.data.ptype === "input.note")) {
      setMsg({ ok: false, text: "A flow has exactly one Clinical note input." });
      return;
    }
    const position = screenToFlowPosition({ x: e.clientX - 95, y: e.clientY - 30 });
    let i = 1;
    const base = type.split(".").pop() ?? "node";
    while (nodes.some((n) => n.id === `${base}${i}`)) i++;
    const id = `${base}${i}`;
    setNodes((ns) => [...ns, { id, type: "fnode", position, data: { ptype: type, config: defaults(p), problems: [], ran: false, port: null } }]);
    setSelected(id);
    setDirty(true);
  }, [nodes, setNodes, screenToFlowPosition]);

  const updateConfig = (id: string, name: string, v: unknown) => {
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, config: { ...n.data.config, [name]: v } } } : n)));
    setDirty(true);
  };
  const removeNode = (id: string) => {
    setNodes((ns) => ns.filter((n) => n.id !== id));
    setEdges((es) => es.filter((e) => e.source !== id && e.target !== id));
    setSelected(null);
    setDirty(true);
  };

  async function save() {
    const f = toFlow();
    if (!f) return;
    setBusy(true);
    try {
      const r = await api.saveFlow(f);
      setFlow(r.flow);
      setProblems(r.problems);
      setDirty(false);
      const errs = r.problems.filter((p) => p.level === "error").length;
      setMsg({ ok: errs === 0, text: errs ? `Saved with ${errs} problem(s); fix them before running.` : "Saved. The flow compiles to a LangGraph graph." });
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); } finally { setBusy(false); }
  }

  async function testRun() {
    if (dirty) await save();
    setBusy(true); setMsg(null); clearRun();
    try {
      const v = await api.run(testText, flowId);
      setTestView(v);
      const ran = new Map(v.trace.map((t) => [t.node, t.port]));
      setNodes((ns) => ns.map((n) => ({ ...n, data: { ...n.data, ran: ran.has(n.id), port: ran.get(n.id) ?? null } })));
      const order = v.trace.map((t) => t.node).concat(v.waiting_on);
      const pairs = new Set(order.slice(1).map((t, i) => `${order[i]}>${t}`));
      setEdges((es) => es.map((e) => (pairs.has(`${e.source}>${e.target}`) ? { ...e, className: "ran", animated: true } : e)));
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); } finally { setBusy(false); }
  }

  const selNode = nodes.find((n) => n.id === selected);
  const selP = selNode ? PALETTE[selNode.data.ptype] : undefined;
  const errors = problems.filter((p) => p.level === "error");
  const groups = ["input", "model", "logic", "review", "output"];

  if (!flow) return <div className="card">{msg ? <div className="err">{msg.text}</div> : "Loading flow…"}</div>;

  return (
    <>
      <div className="header">
        <div>
          <div className="small"><Link href="/flows">← Flows</Link></div>
          <h1>{flow.name}{dirty && <span className="muted small"> · unsaved</span>}</h1>
          <div className="muted small">Drag steps from the left and connect output ports to inputs. Each node becomes a LangGraph node; ports with several outputs become conditional edges.</div>
        </div>
        <div className="row">
          {errors.length ? <span className="badge crit">{errors.length} problem(s)</span> : <span className="badge good">valid</span>}
          <button onClick={save} disabled={busy} className="primary">Save</button>
        </div>
      </div>
      {msg && <div className={msg.ok ? "okbox" : "err"} style={{ marginBottom: 10 }}>{msg.text}</div>}

      <div className="editor">
        <div className="palette">
          <div className="small muted">Drag onto the canvas</div>
          {groups.map((g) => (
            <div key={g}>
              <div className="group">{CAT_LABEL[g]}</div>
              {palette.filter((p) => p.category === g).map((p) => (
                <div key={p.type} className="pal-item" draggable style={{ ["--c" as string]: CAT_VAR[p.category] }}
                     onDragStart={(e) => { e.dataTransfer.setData("application/codingict-node", p.type); e.dataTransfer.effectAllowed = "move"; }}
                     title={p.description}>
                  <div className="n">{p.label}</div>
                  <div className="d">{p.description}</div>
                </div>
              ))}
            </div>
          ))}
        </div>

        <div className="canvas" ref={wrapper} onDrop={onDrop} onDragOver={onDragOver}>
          <ReactFlow
            nodes={nodes} edges={edges} nodeTypes={nodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeDragStop={() => setDirty(true)}
            onEdgesDelete={() => setDirty(true)}
            onConnect={onConnect}
            onNodeClick={(_, n) => setSelected(n.id)}
            onPaneClick={() => setSelected(null)}
            onNodesDelete={() => { setSelected(null); setDirty(true); }}
            deleteKeyCode={["Backspace", "Delete"]}
            fitView fitViewOptions={{ padding: 0.2 }}
            defaultEdgeOptions={{ type: "smoothstep" }}
          >
            <Background gap={18} />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>
        </div>

        <div className="inspector">
          {selNode && selP ? (
            <div>
              <div className="small muted">{CAT_LABEL[selP.category]} · <span className="mono">{selNode.id}</span></div>
              <h2>{selP.label}</h2>
              <p className="small muted">{selP.description}</p>
              {selP.requires.length > 0 && <p className="small">Needs: {selP.requires.join(", ")}</p>}
              {selP.outputs.length > 1 && <p className="small">Outputs: {selP.outputs.join(" / ")}</p>}
              {selP.fields.map((f) => (
                <FieldInput key={f.name} f={f} value={selNode.data.config[f.name]} onChange={(v) => updateConfig(selNode.id, f.name, v)} />
              ))}
              {selNode.data.problems.length > 0 && (
                <ul className="problems err">{selNode.data.problems.map((p, i) => <li key={i}>{p.message}</li>)}</ul>
              )}
              <button className="danger" onClick={() => removeNode(selNode.id)} style={{ marginTop: 8 }}>Delete node</button>
            </div>
          ) : (
            <div>
              <h2>Flow settings</h2>
              <label className="field"><span>Name</span>
                <input value={flow.name} onChange={(e) => { setFlow({ ...flow, name: e.target.value }); setDirty(true); }} />
              </label>
              <label className="field"><span>Description</span>
                <textarea rows={3} value={flow.description} onChange={(e) => { setFlow({ ...flow, description: e.target.value }); setDirty(true); }} />
              </label>
              <label className="field"><span>Model version</span>
                <select value={flow.settings.model ?? ""} onChange={(e) => { setFlow({ ...flow, settings: { ...flow.settings, model: e.target.value } }); setDirty(true); }}>
                  {models.map((m) => <option key={m.name} value={m.name}>{m.name}{m.dataset?.synthetic ? " (synthetic)" : ""}</option>)}
                </select>
              </label>
              <h3 style={{ marginTop: 14 }}>Problems</h3>
              {problems.length === 0 ? <div className="okbox small">No problems. Ready to run.</div> : (
                <ul className="problems">
                  {problems.map((p, i) => (
                    <li key={i}>
                      <span className={`badge ${p.level === "error" ? "crit" : "warn"}`}>{p.level}</span>{" "}
                      {p.node ? <a href="#" onClick={(e) => { e.preventDefault(); setSelected(p.node); }} className="mono">{p.node}</a> : null} {p.message}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <hr style={{ border: 0, borderTop: "1px solid var(--border)", margin: "16px 0" }} />
          <h3>Test run</h3>
          <select onChange={(e) => { const s = samples.find((x) => x.id === e.target.value); if (s) setTestText(s.text); }} style={{ marginBottom: 6 }}>
            {samples.map((s) => <option key={s.id} value={s.id}>{s.id} · {s.specialty}</option>)}
          </select>
          <textarea rows={6} value={testText} onChange={(e) => setTestText(e.target.value)} />
          <button className="primary" style={{ marginTop: 6 }} onClick={testRun} disabled={busy || errors.length > 0 || testText.length < 20}>
            {busy ? "Running…" : "Run on canvas"}
          </button>
          {testView && (
            <div className="stack small" style={{ marginTop: 10 }}>
              <div><Decision view={testView} /></div>
              <div className="row">{(testView.claim?.icd10.map((c) => c.code) ?? testView.result?.codes.map((c) => c.code) ?? []).map((c) => <span key={c} className="badge">{c}</span>)}
                {testView.result?.em.code && <span className="badge info">{testView.result.em.code}</span>}</div>
              {testView.status === "pending_review" && <div>Paused at a review node. <Link href={`/queue?id=${testView.encounter_id}`}>Open in review queue →</Link></div>}
            </div>
          )}
        </div>
      </div>
    </>
  );
}

export default function FlowEditor({ flowId }: { flowId: string }) {
  return (
    <ReactFlowProvider>
      <Editor flowId={flowId} />
    </ReactFlowProvider>
  );
}
