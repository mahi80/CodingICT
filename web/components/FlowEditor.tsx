"use client";

import {
  Background, BackgroundVariant, Handle, MarkerType, MiniMap, Panel, Position, ReactFlow, ReactFlowProvider,
  SelectionMode, addEdge, useEdgesState, useNodesState, useReactFlow, useViewport,
  type Connection, type Edge, type Node, type NodeProps,
} from "@xyflow/react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import {
  api, type EncounterView, type Flow, type ModelInfo, type PaletteField, type PaletteNode, type Problem, type Sample, type TraceStep,
} from "@/lib/api";
import { Decision } from "@/components/ResultView";

type Rag = "green" | "amber" | "red";
type NodeData = {
  ptype: string;
  config: Record<string, unknown>;
  problems: Problem[];
  ran: boolean;
  port: string | null;
  rag?: Rag | null;
  ragNote?: string;
};
const RAG_COLOR: Record<Rag, string> = { green: "#2f8f4e", amber: "#e0a21a", red: "#cf4335" };
const RAG_WORD: Record<Rag, string> = { green: "Working", amber: "Needs a person", red: "Failed" };

/** Traffic-light status of one step in a finished run, from what it did with the note. */
function ragOf(step: TraceStep, view: EncounterView): { rag: Rag; note: string } {
  const port = step.port;
  if (step.type === "gate.validation" && port === "exception") {
    const hard = view.result?.validation?.some((f) => f.severity === "hard");
    return hard ? { rag: "red", note: "A hard finding stopped this claim" } : { rag: "amber", note: "A soft finding sent this to a coder" };
  }
  if (step.type === "edits.prebill" && port === "exception") {
    const deny = (view.claim?.edits ?? view.result?.edits)?.findings.some((f) => f.severity === "deny");
    return deny ? { rag: "red", note: "A payer edit would deny this claim" } : { rag: "amber", note: "A payer edit asks for a review" };
  }
  if (step.type === "gate.confidence" && port === "fail") return { rag: "red", note: "Below the confidence bar" };
  if (step.type === "llm.review" && port === "disagree") return { rag: "amber", note: "The AI second opinion disagrees" };
  if (port && ["review", "discrepancy", "flagged", "exception"].includes(port)) return { rag: "amber", note: "Sent to a coder" };
  return { rag: "green", note: "Passed" };
}

/** Three lamps; the lit one is the status. Never colour alone: the word sits next to it. */
function Lamp({ rag, note }: { rag: Rag; note?: string }) {
  return (
    <span className="lamp" title={`${RAG_WORD[rag]}${note ? `: ${note}` : ""}`}>
      {(["red", "amber", "green"] as Rag[]).map((c) => <i key={c} className={c === rag ? `on ${c}` : ""} />)}
    </span>
  );
}
type FNode = Node<NodeData, "fnode">;
type Snap = { nodes: FNode[]; edges: Edge[] };

const CAT_VAR: Record<string, string> = {
  input: "var(--cat-input)", model: "var(--cat-model)", logic: "var(--cat-logic)",
  review: "var(--cat-review)", output: "var(--cat-output)",
};
const CAT_LABEL: Record<string, string> = {
  input: "Input", model: "Model", logic: "Logic", review: "Human review", output: "Output",
};

const ico = (d: ReactNode, s = 14) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>{d}</svg>
);
const CAT_ICON: Record<string, ReactNode> = {
  input: ico(<><path d="M4 4h12l4 4v12H4z" /><path d="M8 12h8M8 16h5" /></>),
  model: ico(<><circle cx="6" cy="6" r="2" /><circle cx="6" cy="18" r="2" /><circle cx="18" cy="12" r="2" /><path d="M8 6l8 6M8 18l8-6" /></>),
  logic: ico(<><path d="M6 3v6a4 4 0 0 0 4 4h4a4 4 0 0 1 4 4v4M6 21V9" /></>),
  review: ico(<><circle cx="12" cy="8" r="4" /><path d="M4 21c1-4 4-6 8-6s7 2 8 6" /></>),
  output: ico(<><path d="M5 12.5l4.5 4.5L19 7" /></>),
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
    <div className={`fnode compact ${selected ? "selected open" : ""} ${hasErr ? "err" : ""} ${data.ran ? "ran" : ""}`}
         style={{ ["--c" as string]: CAT_VAR[p.category] }}>
      {p.inputs > 0 && <Handle type="target" position={Position.Left} style={{ top: 17 }} />}
      <div className="h" title="Click to see details">
        <span className="k">{CAT_ICON[p.category]}<b>{p.label}</b></span>
        {hasErr && <span className="badge crit" title={data.problems.map((x) => x.message).join("\n")}>fix</span>}
        {data.rag && <Lamp rag={data.rag} note={data.ragNote} />}
      </div>
      {selected && (
        <>
          <div className="cat">{CAT_LABEL[p.category]}</div>
          {data.rag ? <div className={`cfg rag-${data.rag}`}>{RAG_WORD[data.rag]}: {data.ragNote}</div> : cfg && <div className="cfg">{cfg}</div>}
        </>
      )}
      {p.outputs.length === 1 && <Handle type="source" position={Position.Right} id={p.outputs[0]} style={{ top: 17 }} />}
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

/** Left-to-right layers by longest path from the roots; keeps each layer ordered by current height. */
function arrange(nodes: FNode[], edges: Edge[]): FNode[] {
  const layer = new Map<string, number>(nodes.map((n) => [n.id, 0]));
  for (let i = 0; i < nodes.length; i++) {
    let changed = false;
    for (const e of edges) {
      const next = (layer.get(e.source) ?? 0) + 1;
      if (next > (layer.get(e.target) ?? 0) && next <= nodes.length) { layer.set(e.target, next); changed = true; }
    }
    if (!changed) break;
  }
  const byLayer = new Map<number, FNode[]>();
  for (const n of nodes) {
    const l = layer.get(n.id) ?? 0;
    byLayer.set(l, [...(byLayer.get(l) ?? []), n]);
  }
  // Long pipelines wrap after six columns so the whole flow stays readable at a normal zoom.
  const perRow = 5;
  const layers = [...byLayer.keys()].sort((x, y) => x - y);
  const rows = Math.ceil(layers.length / perRow);
  const rowH: number[] = [];
  for (let r = 0; r < rows; r++) {
    rowH[r] = Math.max(...layers.slice(r * perRow, (r + 1) * perRow).map((l) => (byLayer.get(l)?.length ?? 1) * 92));
  }
  const pos = new Map<string, { x: number; y: number }>();
  layers.forEach((l, idx) => {
    const r = Math.floor(idx / perRow), col = idx % perRow;
    const ns = byLayer.get(l) ?? [];
    ns.sort((a, b) => a.position.y - b.position.y);
    const top = rowH.slice(0, r).reduce((t, h) => t + h + 70, 0);
    ns.forEach((n, i) => pos.set(n.id, { x: col * 214, y: top + (rowH[r] - ns.length * 92) / 2 + i * 92 }));
  });
  return nodes.map((n) => ({ ...n, position: pos.get(n.id) ?? n.position }));
}

function FieldInput({ f, value, onChange }: { f: PaletteField; value: unknown; onChange: (v: unknown) => void }) {
  if (f.type === "boolean")
    return (
      <label className="row small" style={{ marginBottom: 12 }}>
        <input type="checkbox" style={{ width: "auto" }} checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />
        {f.label}
      </label>
    );
  if (f.type === "multiselect") {
    const cur = Array.isArray(value) ? (value as string[]) : [];
    return (
      <div className="field" style={{ marginBottom: 12 }}>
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

/** A panel width the user drags with the mouse; remembered per browser. */
function usePanel(key: string, init: number, min: number, max: number) {
  const [w, setW] = useState(init);
  useEffect(() => {
    try {
      const v = Number(localStorage.getItem(key));
      if (v >= min && v <= max) setW(v);
    } catch { /* storage unavailable: keep the default */ }
  }, [key, min, max]);
  const start = useCallback((dir: 1 | -1) => (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const el = e.currentTarget;
    const x0 = e.clientX, w0 = w;
    let last = w0;
    el.setPointerCapture(e.pointerId);
    el.classList.add("drag");
    const move = (ev: PointerEvent) => { last = Math.min(max, Math.max(min, w0 + dir * (ev.clientX - x0))); setW(last); };
    const up = () => {
      el.classList.remove("drag");
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
      try { localStorage.setItem(key, String(last)); } catch { /* ignore */ }
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
  }, [w, min, max, key]);
  return [w, start] as const;
}

const Ic = {
  undo: ico(<><path d="M9 14L4 9l5-5" /><path d="M4 9h10a6 6 0 0 1 0 12h-3" /></>, 16),
  redo: ico(<><path d="M15 14l5-5-5-5" /><path d="M20 9H10a6 6 0 0 0 0 12h3" /></>, 16),
  arrange: ico(<><rect x="3" y="4" width="6" height="5" rx="1" /><rect x="15" y="4" width="6" height="5" rx="1" /><rect x="9" y="15" width="6" height="5" rx="1" /><path d="M6 9v3h12V9M12 12v3" /></>, 16),
  full: ico(<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />, 16),
  hist: ico(<path d="M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 8v5l3 2" />, 16),
  exit: ico(<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" />, 16),
  pan: ico(<path d="M8 11V5a1.5 1.5 0 0 1 3 0v5m0-1V4a1.5 1.5 0 0 1 3 0v6m0-3a1.5 1.5 0 0 1 3 0v8a6 6 0 0 1-6 6h-1a6 6 0 0 1-5-3l-2-4a1.5 1.5 0 0 1 2.5-1.5L8 15" />, 16),
  select: ico(<path d="M5 3l14 7-6 2-2 6z" />, 16),
  minus: ico(<path d="M5 12h14" />, 16),
  plus: ico(<path d="M12 5v14M5 12h14" />, 16),
  fit: ico(<><path d="M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4" /><rect x="9" y="9" width="6" height="6" rx="1" /></>, 16),
  grid: ico(<path d="M4 4h16v16H4zM4 12h16M12 4v16" />, 16),
  map: ico(<><rect x="3" y="5" width="18" height="14" rx="2" /><rect x="12" y="11" width="6" height="5" rx="1" /></>, 16),
  left: ico(<><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /></>, 16),
  right: ico(<><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M15 4v16" /></>, 16),
};

function Dock({ tool, setTool, snap, setSnap, map, setMap }: {
  tool: "pan" | "select"; setTool: (t: "pan" | "select") => void;
  snap: boolean; setSnap: (b: boolean) => void; map: boolean; setMap: (b: boolean) => void;
}) {
  const { zoomIn, zoomOut, zoomTo, fitView } = useReactFlow();
  const { zoom } = useViewport();
  return (
    <Panel position="bottom-center">
      <div className="dock" role="toolbar" aria-label="Canvas tools">
        <button className={tool === "pan" ? "on" : ""} onClick={() => setTool("pan")} title="Move the canvas by dragging">{Ic.pan}</button>
        <button className={tool === "select" ? "on" : ""} onClick={() => setTool("select")} title="Drag a box to select several steps">{Ic.select}</button>
        <span className="sep" />
        <button onClick={() => zoomOut({ duration: 150 })} title="Zoom out">{Ic.minus}</button>
        <button className="pct" onClick={() => zoomTo(1, { duration: 150 })} title="Reset to 100%">{Math.round(zoom * 100)}%</button>
        <button onClick={() => zoomIn({ duration: 150 })} title="Zoom in">{Ic.plus}</button>
        <button onClick={() => fitView({ padding: 0.12, maxZoom: 1, duration: 250 })} title="Fit the whole flow">{Ic.fit}</button>
        <span className="sep" />
        <button className={snap ? "on" : ""} onClick={() => setSnap(!snap)} title="Snap steps to the grid">{Ic.grid}</button>
        <button className={map ? "on" : ""} onClick={() => setMap(!map)} title="Overview map">{Ic.map}</button>
      </div>
    </Panel>
  );
}

function Editor({ flowId }: { flowId: string }) {
  const [palette, setPalette] = useState<PaletteNode[]>([]);
  const [openPal, setOpenPal] = useState<string | null>(null);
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
  const [tab, setTab] = useState<"step" | "run">("step");
  const [find, setFind] = useState("");
  const [tool, setTool] = useState<"pan" | "select">("pan");
  const [snap, setSnap] = useState(true);
  const [map, setMap] = useState(false);
  const [full, setFull] = useState(false);
  const [showPal, setShowPal] = useState(true);
  const [showIns, setShowIns] = useState(false); // opens when a step is clicked, so the canvas gets the room
  const [pw, startPal] = usePanel("codingict.palette", 210, 170, 460);
  const [iw, startIns] = usePanel("codingict.inspector", 330, 260, 640);
  const { screenToFlowPosition, fitView } = useReactFlow();

  // ---------------------------------------------------------------- undo / redo
  const nodesRef = useRef<FNode[]>([]);
  const edgesRef = useRef<Edge[]>([]);
  nodesRef.current = nodes;
  edgesRef.current = edges;
  const past = useRef<Snap[]>([]);
  const future = useRef<Snap[]>([]);
  const lastPush = useRef(0);
  const [, bump] = useState(0);
  const snapshot = useCallback((throttle = false) => {
    const now = Date.now();
    if (throttle && now - lastPush.current < 900) return;
    lastPush.current = now;
    past.current.push({ nodes: nodesRef.current, edges: edgesRef.current });
    if (past.current.length > 80) past.current.shift();
    future.current = [];
    bump((n) => n + 1);
  }, []);
  const restore = (s: Snap) => {
    setNodes(s.nodes.map((n) => ({ ...n, data: { ...n.data, ran: false, port: null, rag: null, ragNote: undefined } })));
    setEdges(s.edges.map((e) => ({ ...e, className: undefined, animated: false, markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18 } })));
    setDirty(true);
    bump((n) => n + 1);
  };
  const undo = useCallback(() => {
    const s = past.current.pop();
    if (!s) return;
    future.current.push({ nodes: nodesRef.current, edges: edgesRef.current });
    restore(s);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const redo = useCallback(() => {
    const s = future.current.pop();
    if (!s) return;
    past.current.push({ nodes: nodesRef.current, edges: edgesRef.current });
    restore(s);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---------------------------------------------------------------- load
  useEffect(() => {
    Promise.all([api.palette(), api.flow(flowId), api.models()]).then(([pal, f, ms]) => {
      PALETTE = Object.fromEntries(pal.map((p) => [p.type, p]));
      setPalette(pal);
      setModels(ms);
      setFlow(f.flow);
      setProblems(f.problems);
      const loaded: FNode[] = f.flow.nodes.map((n) => ({
        id: n.id, type: "fnode", position: n.position ?? { x: 0, y: 0 },
        data: { ptype: n.type, config: { ...defaults(PALETTE[n.type] ?? ({ fields: [] } as unknown as PaletteNode)), ...n.config }, problems: [], ran: false, port: null },
      }));
      const loadedEdges: Edge[] = f.flow.edges.map((e) => ({
        id: e.id ?? `${e.source}-${e.sourceHandle ?? "out"}-${e.target}`, source: e.source, target: e.target,
        sourceHandle: e.sourceHandle ?? PALETTE[f.flow.nodes.find((n) => n.id === e.source)?.type ?? ""]?.outputs[0],
        label: (PALETTE[f.flow.nodes.find((n) => n.id === e.source)?.type ?? ""]?.outputs.length ?? 0) > 1 ? e.sourceHandle ?? undefined : undefined,
      }));
      // Flows saved with the old big cards are spread far apart (or overlap): lay them out once, at the compact size, on open.
      const xs = loaded.map((n) => n.position.x);
      const sparse = loaded.length >= 5 && (Math.max(...xs) - Math.min(...xs)) / (loaded.length - 1) > 240;
      const crowded = sparse || loaded.some((a, i) => loaded.slice(i + 1).some((b) => Math.abs(a.position.x - b.position.x) < 170 && Math.abs(a.position.y - b.position.y) < 50));
      setNodes(crowded ? arrange(loaded, loadedEdges) : loaded);
      setEdges(loadedEdges);
      if (crowded) setDirty(true);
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
    setNodes((ns) => ns.map((n) => (n.data.ran || n.data.rag ? { ...n, data: { ...n.data, ran: false, port: null, rag: null, ragNote: undefined } } : n)));
    setEdges((es) => es.map((e) => (e.className ? { ...e, className: undefined, animated: false, markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18 } } : e)));
  }, [setNodes, setEdges]);

  const onConnect = useCallback((c: Connection) => {
    snapshot();
    const src = nodes.find((n) => n.id === c.source);
    const p = src ? PALETTE[src.data.ptype] : undefined;
    const handle = c.sourceHandle ?? p?.outputs[0] ?? "out";
    setEdges((es) => addEdge(
      { ...c, sourceHandle: handle, id: `${c.source}-${handle}-${c.target}`, label: (p?.outputs.length ?? 0) > 1 ? handle : undefined },
      es.filter((e) => !(e.source === c.source && (e.sourceHandle ?? "out") === handle)), // one edge per output port
    ));
    setDirty(true);
    clearRun();
  }, [nodes, setEdges, clearRun, snapshot]);

  const addNode = useCallback((type: string, position: { x: number; y: number }) => {
    const p = PALETTE[type];
    if (!p) return;
    if (type === "input.note" && nodesRef.current.some((n) => n.data.ptype === "input.note")) {
      setMsg({ ok: false, text: "A flow has exactly one clinical note input." });
      return;
    }
    snapshot();
    let i = 1;
    const base = type.split(".").pop() ?? "node";
    while (nodesRef.current.some((n) => n.id === `${base}${i}`)) i++;
    const id = `${base}${i}`;
    // Auto-connect: if exactly one step is selected and its only output is free, link it to the new step.
    const sel = nodesRef.current.filter((n) => n.selected);
    const from = sel.length === 1 ? sel[0] : null;
    const fp = from ? PALETTE[from.data.ptype] : null;
    if (from && fp && p.inputs > 0 && fp.outputs.length === 1 && !edgesRef.current.some((e) => e.source === from.id)) {
      const h = fp.outputs[0];
      setEdges((es) => [...es, { id: `${from.id}-${h}-${id}`, source: from.id, sourceHandle: h, target: id }]);
      setMsg({ ok: true, text: `Connected ${fp.label} to ${p.label}.` });
    }
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { id, type: "fnode", position, selected: true, data: { ptype: type, config: defaults(p), problems: [], ran: false, port: null } }]);
    setSelected(id);
    setTab("step");
    setShowIns(true);
    setDirty(true);
  }, [setNodes, setEdges, snapshot]);

  const onDragOver = useCallback((e: React.DragEvent) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; }, []);
  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    const type = e.dataTransfer.getData("application/codingict-node");
    if (!type) return;
    addNode(type, screenToFlowPosition({ x: e.clientX - 108, y: e.clientY - 40 }));
  }, [addNode, screenToFlowPosition]);

  const addAtCenter = (type: string) => {
    const el = document.querySelector(".studio .canvas") as HTMLElement | null;
    const r = el?.getBoundingClientRect();
    const sel = nodesRef.current.filter((n) => n.selected);
    if (sel.length === 1) {
      addNode(type, { x: sel[0].position.x + 214, y: sel[0].position.y + (edgesRef.current.some((e) => e.source === sel[0].id) ? 80 : 0) });
      return;
    }
    const jitter = (nodesRef.current.length % 5) * 24;
    addNode(type, screenToFlowPosition({ x: (r ? r.left + r.width / 2 : 600) - 108 + jitter, y: (r ? r.top + r.height / 2 : 300) - 40 + jitter }));
  };

  const clip = useRef<{ nodes: FNode[]; edges: Edge[] } | null>(null);
  const copySel = useCallback(() => {
    const ns = nodesRef.current.filter((n) => n.selected && n.data.ptype !== "input.note");
    if (!ns.length) return false;
    const ids = new Set(ns.map((n) => n.id));
    clip.current = { nodes: ns, edges: edgesRef.current.filter((e) => ids.has(e.source) && ids.has(e.target)) };
    return true;
  }, []);
  const paste = useCallback(() => {
    const c = clip.current;
    if (!c) return;
    snapshot();
    const taken = new Set(nodesRef.current.map((n) => n.id));
    const map = new Map<string, string>();
    for (const n of c.nodes) {
      const base = n.data.ptype.split(".").pop() ?? "node";
      let i = 1;
      while (taken.has(`${base}${i}`)) i++;
      taken.add(`${base}${i}`);
      map.set(n.id, `${base}${i}`);
    }
    const fresh: FNode[] = c.nodes.map((n) => ({ ...n, id: map.get(n.id)!, selected: true, position: { x: n.position.x + 40, y: n.position.y + 60 }, data: { ...n.data, config: { ...n.data.config }, problems: [], rag: undefined, ragNote: undefined, ran: false, port: null } }));
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), ...fresh]);
    setEdges((es) => [...es, ...c.edges.map((e) => ({ ...e, id: `${map.get(e.source)}-${e.sourceHandle ?? "out"}-${map.get(e.target)}`, source: map.get(e.source)!, target: map.get(e.target)!, selected: false }))]);
    clip.current = { nodes: fresh.map((n, i) => ({ ...n, position: { x: c.nodes[i].position.x + 40, y: c.nodes[i].position.y + 60 } })), edges: c.edges };
    setDirty(true);
    setMsg({ ok: true, text: `Pasted ${fresh.length} step${fresh.length === 1 ? "" : "s"}.` });
  }, [setNodes, setEdges, snapshot]);

  // History
  const [hist, setHist] = useState<{ id: string; saved: number; nodes: number; edges: number }[] | null>(null);
  async function openHistory() {
    if (hist) { setHist(null); return; }
    try {
      const r = await fetch(`/api/flows/${flowId}/versions`, { cache: "no-store" });
      setHist(r.ok ? (await r.json()).items : []);
    } catch { setHist([]); }
  }
  async function restoreVersion(vid: string) {
    const r = await fetch(`/api/flows/${flowId}/versions/${vid}`, { cache: "no-store" });
    if (!r.ok) { setMsg({ ok: false, text: "That version could not be loaded." }); return; }
    const f = (await r.json()).flow as Flow;
    snapshot();
    setNodes(f.nodes.map((n) => ({
      id: n.id, type: "fnode" as const, position: n.position ?? { x: 0, y: 0 },
      data: { ptype: n.type, config: { ...defaults(PALETTE[n.type] ?? ({ fields: [] } as unknown as PaletteNode)), ...n.config }, problems: [], ran: false, port: null },
    })));
    setEdges(f.edges.map((e) => ({ id: e.id ?? `${e.source}-${e.sourceHandle ?? "out"}-${e.target}`, source: e.source, target: e.target, sourceHandle: e.sourceHandle ?? PALETTE[f.nodes.find((n) => n.id === e.source)?.type ?? ""]?.outputs[0] })));
    setHist(null); setDirty(true);
    setMsg({ ok: true, text: "Loaded the earlier version. Press Save to keep it; Undo brings the current one back." });
    setTimeout(() => fitView({ padding: 0.12, maxZoom: 1, duration: 300 }), 40);
  }

  const updateConfig = (id: string, name: string, v: unknown) => {
    snapshot(true);
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, config: { ...n.data.config, [name]: v } } } : n)));
    setDirty(true);
  };
  const removeNode = (id: string) => {
    snapshot();
    setNodes((ns) => ns.filter((n) => n.id !== id));
    setEdges((es) => es.filter((e) => e.source !== id && e.target !== id));
    setSelected(null);
    setDirty(true);
  };
  const tidy = () => {
    snapshot();
    setNodes((ns) => arrange(ns, edgesRef.current));
    setDirty(true);
    setTimeout(() => fitView({ padding: 0.12, maxZoom: 1, duration: 300 }), 40);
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
      setMsg({ ok: errs === 0, text: errs ? `Saved with ${errs} problem${errs === 1 ? "" : "s"}. Fix them before running.` : "Saved. The flow is ready to run." });
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); } finally { setBusy(false); }
  }

  async function testRun() {
    if (dirty) await save();
    setBusy(true); setMsg(null); clearRun();
    try {
      const v = await api.run(testText, flowId);
      setTestView(v);
      const status = new Map<string, { rag: Rag; note: string; port: string | null }>();
      for (const t of v.trace) status.set(t.node, { ...ragOf(t, v), port: t.port });
      for (const w of v.waiting_on) status.set(w, { rag: "amber", note: "Waiting for a coder in the review queue", port: null });
      setNodes((ns) => ns.map((n) => {
        const st = status.get(n.id);
        return { ...n, data: { ...n.data, ran: !!st, port: st?.port ?? null, rag: st?.rag ?? null, ragNote: st?.note } };
      }));
      const order = v.trace.map((t) => t.node).concat(v.waiting_on);
      const pairs = new Map<string, Rag>();
      order.slice(1).forEach((t, i) => pairs.set(`${order[i]}>${t}`, status.get(order[i])?.rag ?? "green"));
      setEdges((es) => es.map((e) => {
        const r = pairs.get(`${e.source}>${e.target}`);
        return r ? { ...e, className: `ran rag-${r}`, animated: r === "green", markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18, color: RAG_COLOR[r] } } : e;
      }));
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); } finally { setBusy(false); }
  }

  // ---------------------------------------------------------------- keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement)?.tagName ?? "");
      const mod = e.metaKey || e.ctrlKey;
      if (e.key === "Escape" && full) setFull(false);
      else if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); void save(); }
      else if (!typing && mod && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); }
      else if (!typing && mod && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); }
      else if (!typing && mod && e.key.toLowerCase() === "c") { copySel(); }
      else if (!typing && mod && e.key.toLowerCase() === "v") { e.preventDefault(); paste(); }
      else if (!typing && mod && e.key.toLowerCase() === "d") { e.preventDefault(); if (copySel()) paste(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [full, undo, redo, dirty, flow, nodes, edges, copySel, paste]);
  useEffect(() => {
    if (!full) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = prev; };
  }, [full]);
  useEffect(() => {
    const t = setTimeout(() => fitView({ padding: 0.12, minZoom: 0.4, maxZoom: 1, duration: 200 }), 120);
    return () => clearTimeout(t);
    // refit when the stage changes size
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [full]);

  const badNodes = useMemo(() => new Set(problems.filter((p) => p.level === "error" && p.node).map((p) => p.node as string)), [problems]);
  const shownEdges = useMemo(
    () => edges.map((e) => (!e.className && (badNodes.has(e.source) || badNodes.has(e.target)) ? { ...e, className: "bad", markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18, color: RAG_COLOR.red } } : e)),
    [edges, badNodes],
  );
  const selNode = nodes.find((n) => n.id === selected);
  const selP = selNode ? PALETTE[selNode.data.ptype] : undefined;
  const errors = problems.filter((p) => p.level === "error");
  const groups = ["input", "model", "logic", "review", "output"];
  const q = find.trim().toLowerCase();

  if (!flow) return <div className="card">{msg ? <div className="err">{msg.text}</div> : "Loading flow…"}</div>;

  const bodyClass = `studio-body${showPal ? "" : " no-palette"}${showIns ? "" : " no-inspector"}`;
  const style = { ["--pw" as string]: `${pw}px`, ["--iw" as string]: `${iw}px` } as CSSProperties;

  return (
    <div className={`studio ${full ? "full" : ""}`} style={style}>
      <div className="studio-top">
        <Link href="/flows" className="small" title="Back to all flows">All flows</Link>
        <span className="sep" />
        <Link href={`/?flow=${encodeURIComponent(flow.id)}`} className="small" title="Run a note through this flow in the workbench">Run in workbench</Link>
        <span className="sep" />
        <input className="name" aria-label="Flow name" value={flow.name} onChange={(e) => { setFlow({ ...flow, name: e.target.value }); setDirty(true); }} />
        <span className="small muted status">{dirty ? "Unsaved changes" : "Saved"}</span>
        {errors.length ? <span className="badge crit">{errors.length} problem{errors.length === 1 ? "" : "s"}</span> : <span className="badge good">Valid</span>}
        <span className="spacer" />
        <button className={`tool ghost ${showPal ? "on" : ""}`} onClick={() => setShowPal(!showPal)} title="Show or hide the steps panel">{Ic.left}<span className="only-wide">Steps</span></button>
        <button className={`tool ghost ${showIns ? "on" : ""}`} onClick={() => setShowIns(!showIns)} title="Show or hide the details panel">{Ic.right}<span className="only-wide">Details</span></button>
        <span className="sep" />
        <button className="tool ghost" onClick={undo} disabled={!past.current.length} title="Undo (Ctrl+Z)">{Ic.undo}</button>
        <button className="tool ghost" onClick={redo} disabled={!future.current.length} title="Redo (Ctrl+Shift+Z)">{Ic.redo}</button>
        <button className="tool ghost" onClick={tidy} title="Line the steps up left to right">{Ic.arrange}<span className="only-wide">Tidy up</span></button>
        <button className="tool ghost" onClick={() => setFull(!full)} title={full ? "Exit full screen (Esc)" : "Use the whole screen"}>{full ? Ic.exit : Ic.full}<span className="only-wide">{full ? "Exit" : "Full screen"}</span></button>
        <span className="sep" />
        <div style={{ position: "relative" }}>
          <button className="tool ghost" onClick={openHistory} title="Earlier saved versions">{Ic.hist}<span className="only-wide">History</span></button>
          {hist && (
            <div className="histpop">
              <div className="small muted" style={{ padding: "2px 4px 6px" }}>Each save keeps the version before it.</div>
              {hist.length === 0 && <div className="small" style={{ padding: 6 }}>No earlier versions yet.</div>}
              {hist.map((v) => (
                <button key={v.id} onClick={() => restoreVersion(v.id)}>
                  <b>{new Date(v.saved * 1000).toLocaleString()}</b>
                  <span className="small muted">{v.nodes} step{v.nodes === 1 ? "" : "s"}, {v.edges} link{v.edges === 1 ? "" : "s"}</span>
                </button>
              ))}
            </div>
          )}
        </div>
        <button onClick={save} disabled={busy || !dirty} className="primary" title="Save (Ctrl+S)">Save</button>
      </div>

      <div className={bodyClass}>
        <div className="palette">
          <input className="search" placeholder="Find a step" aria-label="Find a step" value={find} onChange={(e) => setFind(e.target.value)} />
          <div className="small muted" style={{ margin: "6px 2px 0" }}>Drag a step onto the canvas, or double-click it. Click a name to read what it does.</div>
          {groups.map((g) => {
            const items = palette.filter((p) => p.category === g && (!q || `${p.label} ${p.description}`.toLowerCase().includes(q)));
            if (!items.length) return null;
            return (
              <div key={g} style={{ ["--c" as string]: CAT_VAR[g] }}>
                <div className="group">{CAT_LABEL[g]}</div>
                {items.map((p) => (
                  <div key={p.type} className={`pal-item${openPal === p.type ? " open" : ""}`} draggable style={{ ["--c" as string]: CAT_VAR[p.category] }}
                       onDragStart={(e) => { e.dataTransfer.setData("application/codingict-node", p.type); e.dataTransfer.effectAllowed = "move"; }}
                       onDoubleClick={() => addAtCenter(p.type)}
                       onClick={() => setOpenPal(openPal === p.type ? null : p.type)}>
                    <div className="n">{p.label}<span aria-hidden>{openPal === p.type ? "\u2212" : "+"}</span></div>
                    {openPal === p.type && <div className="d">{p.description}</div>}
                  </div>
                ))}
              </div>
            );
          })}
        </div>
        <div className="resizer" onPointerDown={startPal(1)} role="separator" aria-orientation="vertical" aria-label="Resize steps panel" />

        <div className={`canvas ${tool === "pan" ? "pan" : ""}`} onDrop={onDrop} onDragOver={onDragOver}>
          <ReactFlow
            nodes={nodes} edges={shownEdges} nodeTypes={nodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeDragStart={() => snapshot()}
            onNodeDragStop={() => setDirty(true)}
            onBeforeDelete={async () => { snapshot(); return true; }}
            onEdgesDelete={() => setDirty(true)}
            onConnect={onConnect}
            onNodeClick={(_, n) => { setSelected(n.id); setTab("step"); setShowIns(true); }}
            onPaneClick={() => setSelected(null)}
            onNodesDelete={() => { setSelected(null); setDirty(true); }}
            deleteKeyCode={["Backspace", "Delete"]}
            panOnDrag={tool === "pan" ? true : [1, 2]}
            selectionOnDrag={tool === "select"}
            selectionMode={SelectionMode.Partial}
            snapToGrid={snap} snapGrid={[20, 20]}
            minZoom={0.15} maxZoom={2.5}
            fitView fitViewOptions={{ padding: 0.12, minZoom: 0.4, maxZoom: 1 }}
            defaultEdgeOptions={{ type: "smoothstep", markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18 } }}
            connectionRadius={28}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={20} size={1.6} />
            {map && <MiniMap pannable zoomable position="top-right" nodeColor={(n) => CAT_VAR[PALETTE[(n.data as NodeData).ptype]?.category ?? "logic"]} />}
            <Dock tool={tool} setTool={setTool} snap={snap} setSnap={setSnap} map={map} setMap={setMap} />
            <Panel position="top-left">
              <div className="legend" aria-label="Status colours">
                <span><i className="green" />Working</span>
                <span><i className="amber" />Needs a person</span>
                <span><i className="red" />Failed or broken</span>
                <span><i className="none" />Not reached</span>
              </div>
            </Panel>
            {nodes.length <= 2 && !testView && (
              <Panel position="top-center"><div className="hint">Drag steps in from the left, then pull from a right-hand dot to a left-hand dot to connect them</div></Panel>
            )}
          </ReactFlow>
        </div>

        <div className="resizer" onPointerDown={startIns(-1)} role="separator" aria-orientation="vertical" aria-label="Resize details panel" />
        <div className="inspector">
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={tab === "step"} className={tab === "step" ? "on" : ""} onClick={() => setTab("step")}>{selNode ? "Step" : "Flow"}</button>
            <button role="tab" aria-selected={tab === "run"} className={tab === "run" ? "on" : ""} onClick={() => setTab("run")}>Test run</button>
          </div>
          <div className="tabpane">
            {msg && <div className={msg.ok ? "okbox" : "err"} style={{ marginBottom: 12 }}>{msg.text}</div>}
            {tab === "step" && (selNode && selP ? (
              <div>
                <div className="small muted">{CAT_LABEL[selP.category]} step <span className="mono">{selNode.id}</span></div>
                <h2>{selP.label}</h2>
                <p className="small muted">{selP.description}</p>
                {selP.requires.length > 0 && <p className="small">Needs: {selP.requires.join(", ")}</p>}
                {selP.outputs.length > 1 && <p className="small">Branches: {selP.outputs.join(", ")}</p>}
                {selP.fields.map((f) => (
                  <FieldInput key={f.name} f={f} value={selNode.data.config[f.name]} onChange={(v) => updateConfig(selNode.id, f.name, v)} />
                ))}
                {selNode.data.problems.length > 0 && (
                  <ul className="problems err">{selNode.data.problems.map((p, i) => <li key={i}>{p.message}</li>)}</ul>
                )}
                <button className="danger" onClick={() => removeNode(selNode.id)} style={{ marginTop: 8 }}>Delete step</button>
              </div>
            ) : (
              <div>
                <label className="field"><span>Description</span>
                  <textarea rows={3} style={{ fontFamily: "var(--font)", fontSize: 14 }} value={flow.description} onChange={(e) => { setFlow({ ...flow, description: e.target.value }); setDirty(true); }} />
                </label>
                <label className="field"><span>Model version</span>
                  <select value={flow.settings.model ?? ""} onChange={(e) => { setFlow({ ...flow, settings: { ...flow.settings, model: e.target.value } }); setDirty(true); }}>
                    {models.map((m) => <option key={m.name} value={m.name}>{m.name}{m.dataset?.synthetic ? " (synthetic)" : ""}</option>)}
                  </select>
                </label>
                <h3 style={{ marginTop: 16 }}>Problems</h3>
                {problems.length === 0 ? <div className="okbox small">No problems. This flow can run.</div> : (
                  <ul className="problems list-reset">
                    {problems.map((p, i) => (
                      <li key={i}>
                        <span className={`badge ${p.level === "error" ? "crit" : "warn"}`}>{p.level}</span>{" "}
                        {p.node ? <a href="#" onClick={(e) => { e.preventDefault(); setSelected(p.node); }} className="mono">{p.node}</a> : null} {p.message}
                      </li>
                    ))}
                  </ul>
                )}
                <p className="small muted" style={{ marginTop: 14 }}>Select a step on the canvas to edit it. Scroll to zoom, drag to move around, and drag the dividers to resize the panels.</p>
              </div>
            ))}
            {tab === "run" && (
              <div>
                <label className="field"><span>Sample note</span>
                  <select onChange={(e) => { const s = samples.find((x) => x.id === e.target.value); if (s) setTestText(s.text); }}>
                    {samples.map((s) => <option key={s.id} value={s.id}>{s.id}: {s.specialty}</option>)}
                  </select>
                </label>
                <textarea rows={9} value={testText} onChange={(e) => setTestText(e.target.value)} aria-label="Note to run" />
                <button className="primary wide" style={{ marginTop: 8 }} onClick={testRun} disabled={busy || errors.length > 0 || testText.length < 20}>
                  {busy ? "Running…" : "Run on the canvas"}
                </button>
                {errors.length > 0 && <p className="small muted" style={{ marginTop: 6 }}>Fix the problems in this flow before running it.</p>}
                {testView && (
                  <div className="stack small" style={{ marginTop: 14 }}>
                    <div><Decision view={testView} /></div>
                    <div className="row">{(testView.claim?.icd10.map((c) => c.code) ?? testView.result?.codes.map((c) => c.code) ?? []).map((c) => <span key={c} className="badge">{c}</span>)}
                      {testView.result?.em.code && <span className="badge info">{testView.result.em.code}</span>}</div>
                    {testView.status === "pending_review" && <div>Paused at a review step. <Link href={`/queue?id=${testView.encounter_id}`}>Open it in the review queue</Link></div>}
                    <div className="muted">The steps this note went through are highlighted on the canvas.</div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export default function FlowEditor({ flowId }: { flowId: string }) {
  return (
    <ReactFlowProvider>
      <Editor flowId={flowId} />
    </ReactFlowProvider>
  );
}
