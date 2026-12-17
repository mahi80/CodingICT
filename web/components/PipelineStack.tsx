"use client";

import { useState } from "react";

// A note falls through four layers. Pure CSS 3D: layers are flat slabs in an isometric stack.
const LAYERS = [
  { k: "read", t: "Read", d: "A transformer trained on your own labeled notes finds the clinical concepts and marks the words behind each one." },
  { k: "rules", t: "Apply the guidelines", d: "ICD-10-CM guideline rules turn concepts into final codes. Medical decision-making rules set the E/M level." },
  { k: "decide", t: "Decide", d: "It auto-codes only where it can meet your precision target. Anything it is unsure about goes to a coder." },
  { k: "learn", t: "Learn", d: "Each approval or correction is a reward. A new model goes live only if it beats the current one on held-out data." },
];

function Face({ k }: { k: string }) {
  if (k === "read")
    return (
      <div className="pf pf-read">
        <i style={{ width: "86%" }} /><i className="hl" style={{ width: "58%" }} /><i style={{ width: "74%" }} /><i className="hl" style={{ width: "40%" }} /><i style={{ width: "66%" }} />
      </div>
    );
  if (k === "rules")
    return (
      <div className="pf pf-rules"><b>E11.22</b><b>N18.30</b><b>99214</b></div>
    );
  if (k === "decide")
    return (
      <div className="pf pf-decide">
        <span className="lamp" />
        <span className="br a">auto</span>
        <span className="br r">review</span>
      </div>
    );
  return (
    <div className="pf pf-learn">
      <svg viewBox="0 0 120 60" preserveAspectRatio="none"><polyline points="2,52 24,46 46,40 62,30 84,20 118,6" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" /></svg>
    </div>
  );
}

export default function PipelineStack() {
  const [on, setOn] = useState(0);
  return (
    <div className="pipe">
      <div className="pipe-scene" aria-hidden>
        <div className="pipe-stage">
          {LAYERS.map((l, i) => (
            <div
              key={l.k}
              className={`slab${on === i ? " on" : ""}`}
              style={{ ["--z" as string]: `${(LAYERS.length - 1 - i) * 100}px`, ["--i" as string]: i }}
              onMouseEnter={() => setOn(i)}
              onClick={() => setOn(i)}
            >
              <Face k={l.k} />
            </div>
          ))}
          <div className="packet"><i /><i /><i /></div>
          <div className="beam" />
        </div>
      </div>
      <ol className="pipe-list">
        {LAYERS.map((l, i) => (
          <li key={l.k} className={on === i ? "on" : ""}>
            <button type="button" onClick={() => setOn(i)} onFocus={() => setOn(i)} aria-pressed={on === i}>
              <span className="n">{i + 1}</span>
              <span className="tt">{l.t}</span>
            </button>
            <p>{l.d}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}
