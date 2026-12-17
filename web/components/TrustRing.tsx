"use client";

import { useEffect, useRef, useState } from "react";

const ITEMS = [
  { g: "mark", t: "Evidence for every code", d: "Each code links to the sentence that supports it, so coders and auditors see why it was chosen." },
  { g: "shield", t: "Fails safe", d: "Unsure, conflicting or flagged claims go to a person, never straight to the payer." },
  { g: "claim", t: "Clean claims, not just codes", d: "Versioned pre-bill edits check each claim against the payer's rules on the date of service. Any past decision can be replayed." },
  { g: "lock", t: "Private by design", d: "Run the LLM locally with Ollama. Sign in with Google or Microsoft; only approved people get in." },
  { g: "dial", t: "Autonomy you earn", d: "Start in shadow mode: coders confirm every claim while the system's would-be decisions are measured. Turn automation on only where agreement is proven." },
  { g: "loop", t: "Learns from your coders", d: "Reviews feed reinforcement learning, behind a promotion gate that blocks regressions." },
  { g: "table", t: "Your data, no code", d: "Upload labeled notes as CSV or JSON and train. AutoML picks the models and thresholds." },
  { g: "nodes", t: "Your workflow", d: "Drag and drop flows: specialty queues, rule checks, an LLM second opinion, webhooks, all on LangGraph." },
];

function Glyph({ g }: { g: string }) {
  const p = { fill: "none", stroke: "currentColor", strokeWidth: 3, strokeLinecap: "round", strokeLinejoin: "round" } as const;
  return (
    <svg viewBox="0 0 64 64" width="84" height="84" aria-hidden>
      {g === "mark" && (<><path {...p} d="M10 18h44M10 32h44M10 46h30" /><rect x="10" y="26" width="26" height="12" rx="2" fill="#f6d34a" stroke="none" opacity=".9" /><path {...p} d="M10 32h44" /></>)}
      {g === "shield" && <path {...p} d="M32 8l20 8v16c0 12-8 20-20 24C20 52 12 44 12 32V16z M23 32l7 7 12-14" />}
      {g === "claim" && <path {...p} d="M16 8h24l10 10v38H16z M40 8v10h10 M24 34l6 6 11-12" />}
      {g === "lock" && <path {...p} d="M16 28h32v26H16z M22 28v-8a10 10 0 0120 0v8 M32 38v8" />}
      {g === "dial" && <path {...p} d="M10 44a22 22 0 1144 0 M32 44l12-14 M16 44h4 M44 44h4 M32 22v4" />}
      {g === "loop" && <path {...p} d="M50 22a20 20 0 00-34-4 M14 10v10h10 M14 42a20 20 0 0034 4 M50 54V44H40" />}
      {g === "table" && <path {...p} d="M10 14h44v36H10z M10 26h44 M10 38h44 M26 14v36" />}
      {g === "nodes" && <path {...p} d="M14 14h12v12H14z M38 38h12v12H38z M38 14h12v12H38z M26 20h12 M20 26v18h18" />}
    </svg>
  );
}

const N = ITEMS.length;
const STEP = 360 / N;

export default function TrustRing() {
  const [a, setA] = useState(0); // continuous index, so the ring never spins backwards
  const paused = useRef(false);
  const idx = ((a % N) + N) % N;

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const id = setInterval(() => { if (!paused.current) setA((x) => x + 1); }, 3800);
    return () => clearInterval(id);
  }, []);

  const hold = (v: boolean) => () => { paused.current = v; };
  const go = (to: number) => setA((x) => { const d = ((to - x) % N + N + N / 2) % N - N / 2; return x + d; });

  return (
    <div className="ring" onMouseEnter={hold(true)} onMouseLeave={hold(false)} onFocus={hold(true)} onBlur={hold(false)}>
      <div className="ring-scene">
        <div className="ring-stage" style={{ transform: `translateZ(-300px) rotateY(${-a * STEP}deg)` }}>
          {ITEMS.map((it, i) => {
            const d = Math.abs((((i - a) % N) + N + N / 2) % N - N / 2);
            return (
              <button
                key={it.g}
                type="button"
                className={`rcard${i === idx ? " on" : ""}`}
                style={{ transform: `rotateY(${i * STEP}deg) translateZ(300px)`, opacity: d < 0.5 ? 1 : d < 1.5 ? 0.6 : d < 2.5 ? 0.28 : 0.12 }}
                onClick={() => go(i)}
                aria-label={it.t}
              >
                <Glyph g={it.g} />
                <b>{it.t}</b>
              </button>
            );
          })}
        </div>
      </div>
      <div className="ring-info" aria-live="polite">
        <h3>{ITEMS[idx].t}</h3>
        <p>{ITEMS[idx].d}</p>
        <div className="ring-ctl">
          <button type="button" onClick={() => setA((x) => x - 1)} aria-label="Previous">‹</button>
          <span className="dots">{ITEMS.map((it, i) => <i key={it.g} className={i === idx ? "on" : ""} onClick={() => go(i)} />)}</span>
          <button type="button" onClick={() => setA((x) => x + 1)} aria-label="Next">›</button>
        </div>
      </div>
    </div>
  );
}
