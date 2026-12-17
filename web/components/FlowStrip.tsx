"use client";

// The flow a note will run through, as a strip of its steps, so the workbench and the flow builder read as one tool.
// After a run, the steps the note actually passed through are lit and the step where it stopped is marked.
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Flow, type PaletteNode, type TraceStep } from "@/lib/api";

const TONE: Record<string, string> = { input: "#5b6b73", model: "#3b5bdb", logic: "#1f6f6a", review: "#a86200", output: "#1f7a4d" };

/** Steps in the order a note meets them: start at the input and follow the edges, breadth first. */
function ordered(flow: Flow): string[] {
  const input = flow.nodes.find((n) => n.type === "input.note") ?? flow.nodes[0];
  if (!input) return [];
  const seen = new Set<string>([input.id]), out = [input.id], queue = [input.id];
  while (queue.length) {
    const id = queue.shift()!;
    for (const e of flow.edges.filter((x) => x.source === id)) {
      if (!seen.has(e.target)) { seen.add(e.target); out.push(e.target); queue.push(e.target); }
    }
  }
  return out;
}

export default function FlowStrip({ flowId, trace, status, waiting = [] }: { flowId: string; trace?: TraceStep[]; status?: string | null; waiting?: string[] }) {
  const [flow, setFlow] = useState<Flow | null>(null);
  const [pal, setPal] = useState<Record<string, PaletteNode>>({});
  useEffect(() => {
    api.flow(flowId).then((r) => setFlow(r.flow)).catch(() => setFlow(null));
  }, [flowId]);
  useEffect(() => {
    api.palette().then((p) => setPal(Object.fromEntries(p.map((x) => [x.type, x])))).catch(() => {});
  }, []);
  if (!flow) return null;
  const visited = new Set((trace ?? []).map((t) => t.node));
  const paused = new Set(status === "pending_review" ? waiting : []);
  const ids = ordered(flow);
  const byId = Object.fromEntries(flow.nodes.map((n) => [n.id, n]));

  return (
    <div className="flow-strip card">
      <div className="row" style={{ marginBottom: 8 }}>
        <strong>{trace ? "The path this note took" : "This note will run through"}</strong>
        <span className="muted small">{flow.name}</span>
        <span className="spacer" />
        <Link href={`/flows/${encodeURIComponent(flow.id)}`} className="small">Edit this flow in the builder</Link>
      </div>
      <div className="flow-steps">
        {ids.map((id, i) => {
          const n = byId[id], p = pal[n.type];
          const stop = paused.has(id), on = visited.has(id) || stop;
          return (
            <span key={id} className="flow-step-wrap">
              {i > 0 && <span className="flow-arrow" aria-hidden>→</span>}
              <span className={`flow-step ${trace ? (on ? "on" : "off") : ""} ${stop ? "stop" : ""}`}
                    style={{ borderColor: TONE[p?.category ?? "logic"] }} title={p?.description}>
                {p?.label ?? n.type}{stop ? " · waiting" : ""}
              </span>
            </span>
          );
        })}
      </div>
      {trace && <div className="muted small" style={{ marginTop: 6 }}>Lit steps ran for this note. Change the steps or their settings in the builder, then run the note again.</div>}
    </div>
  );
}
