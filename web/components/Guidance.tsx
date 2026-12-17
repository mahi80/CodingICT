"use client";
import { useEffect, useState } from "react";
import { api, type Advice, type EncounterView } from "@/lib/api";

// The path from note to claim, what comes out, and what to check next. It re-asks the server whenever the
// coder changes the selected codes, so the advice follows what they are doing.
export default function Guidance({ view, codes, em }: { view: EncounterView; codes?: string[]; em?: string | null }) {
  const [a, setA] = useState<Advice | null>(null);
  const key = `${view.encounter_id}|${view.status}|${codes?.join(",") ?? ""}|${em ?? ""}`;
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      api.advise(view.encounter_id, codes ? { codes, em: em ?? null } : undefined).then((x) => live && setA(x)).catch(() => live && setA(null));
    }, 250);
    return () => { live = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  if (!a) return null;
  const { stages, output } = a.journey;
  return (
    <div className="card guide">
      <ol className="guide-path" aria-label="Where this encounter is">
        {stages.map((s) => <li key={s.id} data-state={s.state}><span>{s.label}</span></li>)}
      </ol>
      <div className="guide-out">
        <div className="small muted">What comes out</div>
        <div>{output.summary}</div>
        <div className="row" style={{ marginTop: 6 }}>
          {output.icd10.map((c) => <span key={c} className="badge">{c}</span>)}
          {output.em && <span className="badge info">E/M {output.em}</span>}
        </div>
        <div className="small muted" style={{ marginTop: 6 }}>Includes: {output.contains.join(", ")}.</div>
      </div>
      <div className="small muted" style={{ margin: "10px 0 4px" }}>Suggestions</div>
      <ul className="guide-recs">
        {a.recommendations.map((r, i) => (
          <li key={i} data-level={r.level}>
            <b>{r.title}</b>
            <span className="small muted">{r.why}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
